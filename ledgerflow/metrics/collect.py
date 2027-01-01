"""Prometheus collector with 30-second caching over Postgres `ops` and stream state."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from ledgerflow.metrics.stream import StreamMetricsProber, StreamStateSnapshot
from ledgerflow.ops.dbt_results import summarize_dq_results
from ledgerflow.ops.domains import (
    ALL_GOLD_TABLES,
    CRYPTO_DOMAIN,
    DOMAINS,
    STREAM_QUARANTINE_TABLE,
    STREAM_TRADES_TABLE,
)
from ledgerflow.ops.sla import ensure_utc
from ledgerflow.ops.store import (
    RUN_STATUSES,
    DqRecord,
    PostgresOpsStore,
    PublicationRecord,
    utcnow,
)
from ledgerflow.stream import DEFAULT_PRODUCTS, load_stream_settings

try:
    from prometheus_client import CollectorRegistry, generate_latest, make_wsgi_app
    from prometheus_client.core import GaugeMetricFamily

    _HAS_PROMETHEUS_CLIENT = True
except ImportError:  # pragma: no cover - fallback when prometheus-client is not installed yet
    _HAS_PROMETHEUS_CLIENT = False

    class GaugeMetricFamily:  # type: ignore[no-redef]
        """Minimal Prometheus 0.0.4 gauge family fallback matching `prometheus_client`."""

        def __init__(
            self,
            name: str,
            documentation: str,
            value: float | None = None,
            labels: Sequence[str] | None = None,
        ) -> None:
            self.name = name
            self.documentation = documentation
            self._labelnames = tuple(labels or ())
            self.samples: list[tuple[str, dict[str, str], float]] = []
            if value is not None:
                self.add_metric((), value)

        def add_metric(self, labels: Sequence[str], value: float) -> None:
            label_dict = dict(zip(self._labelnames, (str(v) for v in labels), strict=True))
            self.samples.append((self.name, label_dict, float(value)))


log = logging.getLogger("ledgerflow.metrics.collect")

DEFAULT_CACHE_TTL_SECONDS = 30.0
EXPORTER_SOURCES: tuple[str, ...] = ("postgres", "redpanda", "trino")
ORDERED_DOMAINS: tuple[str, ...] = tuple(DOMAINS)
ORDERED_RUN_STATUSES: tuple[str, ...] = ("running", "success", "failed")
assert frozenset(ORDERED_RUN_STATUSES) == RUN_STATUSES

SLA_DATASET_DOMAINS: dict[str, str] = {
    spec.contract_name: domain.name
    for domain in DOMAINS.values()
    for spec in domain.sla_datasets
}

GOLD_TABLE_DOMAINS: dict[str, str] = {}
for _domain in DOMAINS.values():
    for _gold in _domain.gold_tables:
        GOLD_TABLE_DOMAINS.setdefault(_gold.qualified_name, _domain.name)


def build_recon_dataset_domains(products: Sequence[str] = DEFAULT_PRODUCTS) -> dict[str, str]:
    """Return bounded `{dataset: domain}` mapping for `ops.reconciliation_results`."""
    mapping: dict[str, str] = {
        spec.dataset: domain.name
        for domain in DOMAINS.values()
        for spec in domain.reconcile_datasets
    }
    mapping[STREAM_TRADES_TABLE] = CRYPTO_DOMAIN.name
    mapping[STREAM_QUARANTINE_TABLE] = CRYPTO_DOMAIN.name
    for product in products:
        mapping[f"{STREAM_TRADES_TABLE}:{product}"] = CRYPTO_DOMAIN.name
    return mapping


@dataclass(frozen=True)
class DomainRunMetric:
    domain: str
    status: str
    duration_seconds: float
    last_success_age_seconds: float | None = None
    late: bool = False


@dataclass(frozen=True)
class ReconciliationMetric:
    domain: str
    dataset: str
    difference: int
    ok: bool


@dataclass(frozen=True)
class DbtRunMetric:
    domain: str
    failures: int
    warnings: int


@dataclass(frozen=True)
class SlaMetric:
    domain: str
    dataset: str
    age_hours: float | None
    limit_hours: float
    met: bool


@dataclass(frozen=True)
class PublicationMetric:
    domain: str
    table_name: str
    age_seconds: float
    row_count: int


@dataclass(frozen=True)
class OpsMetricsSnapshot:
    runs: tuple[DomainRunMetric, ...] = ()
    reconciliations: tuple[ReconciliationMetric, ...] = ()
    dbt_runs: tuple[DbtRunMetric, ...] = ()
    slas: tuple[SlaMetric, ...] = ()
    publications: tuple[PublicationMetric, ...] = ()


class OpsMetricsSource(Protocol):
    """Source reading latest `ops` metadata metrics."""

    def read_snapshot(self, *, now: datetime) -> OpsMetricsSnapshot: ...


_LATEST_RUNS_SQL = """
WITH latest AS (
    SELECT DISTINCT ON (domain)
        domain, status, started_at, finished_at
    FROM ops.pipeline_runs
    ORDER BY domain, started_at DESC, run_id DESC
),
last_ok AS (
    SELECT domain, max(finished_at) AS last_success_at
    FROM ops.pipeline_runs
    WHERE status = 'success' AND finished_at IS NOT NULL
    GROUP BY domain
)
SELECT l.domain, l.status, l.started_at, l.finished_at, ok.last_success_at
FROM latest AS l
LEFT JOIN last_ok AS ok ON ok.domain = l.domain
ORDER BY l.domain
"""

# Late until a run of the domain finishes after the deadline passed, whatever its result: a failure has its own alert.
_LATE_DOMAINS_SQL = """
SELECT DISTINCT l.domain
FROM ops.late_runs AS l
WHERE NOT EXISTS (
    SELECT 1 FROM ops.pipeline_runs AS p
    WHERE p.domain = l.domain AND p.finished_at >= l.recorded_at
)
"""

_LATEST_RECON_SQL = """
SELECT DISTINCT ON (r.dataset)
    p.domain, r.dataset, r.difference, r.status
FROM ops.reconciliation_results AS r
LEFT JOIN ops.pipeline_runs AS p ON p.run_id = r.run_id
ORDER BY r.dataset, r.checked_at DESC, r.run_id DESC
"""

_LATEST_DQ_SQL = """
WITH latest_dq_run AS (
    SELECT DISTINCT ON (p.domain)
        p.domain, p.run_id
    FROM ops.pipeline_runs AS p
    WHERE EXISTS (SELECT 1 FROM ops.dq_results AS d WHERE d.run_id = p.run_id)
    ORDER BY p.domain, p.started_at DESC, p.run_id DESC
)
SELECT l.domain, d.run_id, d.node, d.resource_type, d.status, d.failures, d.execution_seconds, d.message
FROM latest_dq_run AS l
JOIN ops.dq_results AS d ON d.run_id = l.run_id
ORDER BY l.domain, d.node
"""

_LATEST_SLA_SQL = """
SELECT DISTINCT ON (s.dataset)
    p.domain, s.dataset, s.age_hours, s.sla_hours, s.met
FROM ops.sla_results AS s
LEFT JOIN ops.pipeline_runs AS p ON p.run_id = s.run_id
ORDER BY s.dataset, s.checked_at DESC, s.run_id DESC
"""


class PostgresOpsMetricsSource:
    """Reads bounded `ops` metrics from `PostgresOpsStore`."""

    def __init__(
        self,
        store: PostgresOpsStore,
        *,
        products: Sequence[str] = DEFAULT_PRODUCTS,
    ) -> None:
        self._store = store
        self._recon_domains = build_recon_dataset_domains(products)

    @classmethod
    def from_env(cls, env_file: Path = Path(".env")) -> PostgresOpsMetricsSource:
        stream_cfg = load_stream_settings(env_file)
        return cls(PostgresOpsStore.from_env(env_file), products=stream_cfg.products)

    def read_snapshot(self, *, now: datetime) -> OpsMetricsSnapshot:
        ref_now = ensure_utc(now)
        with self._store._connect() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT to_regclass('ops.pipeline_runs')")
                reg = cur.fetchone()
                if not reg or reg[0] is None:
                    return OpsMetricsSnapshot()

                cur.execute(_LATEST_RUNS_SQL)
                run_rows = cur.fetchall()

                cur.execute(_LATEST_RECON_SQL)
                recon_rows = cur.fetchall()

                cur.execute(_LATEST_DQ_SQL)
                dq_rows = cur.fetchall()

                cur.execute(_LATEST_SLA_SQL)
                sla_rows = cur.fetchall()

                # An `ops` schema created before this table existed gets it with the next `migrate`.
                late_domains: set[str] = set()
                cur.execute("SELECT to_regclass('ops.late_runs')")
                late_reg = cur.fetchone()
                if late_reg and late_reg[0] is not None:
                    cur.execute(_LATE_DOMAINS_SQL)
                    late_domains = {str(row[0]) for row in cur.fetchall()}

        current_pubs = self._store.get_current_publications()
        return OpsMetricsSnapshot(
            runs=tuple(
                replace(run, late=run.domain in late_domains) for run in self._parse_runs(run_rows, ref_now)
            ),
            reconciliations=self._parse_recons(recon_rows),
            dbt_runs=self._parse_dbt(dq_rows),
            slas=self._parse_slas(sla_rows),
            publications=self._parse_publications(current_pubs.values(), ref_now),
        )

    @staticmethod
    def _parse_runs(rows: Sequence[Sequence[Any]], ref_now: datetime) -> tuple[DomainRunMetric, ...]:
        metrics: list[DomainRunMetric] = []
        for row in rows:
            domain = str(row[0])
            status = str(row[1])
            if domain not in DOMAINS or status not in RUN_STATUSES:
                continue
            started_at = ensure_utc(row[2])
            finished_at = ensure_utc(row[3]) if row[3] is not None else None
            end_ts = finished_at if finished_at is not None else ref_now
            duration = max(0.0, (end_ts - started_at).total_seconds())
            last_ok = ensure_utc(row[4]) if row[4] is not None else None
            ok_age = max(0.0, (ref_now - last_ok).total_seconds()) if last_ok is not None else None
            metrics.append(
                DomainRunMetric(
                    domain=domain,
                    status=status,
                    duration_seconds=duration,
                    last_success_age_seconds=ok_age,
                )
            )
        return tuple(metrics)

    def _parse_recons(self, rows: Sequence[Sequence[Any]]) -> tuple[ReconciliationMetric, ...]:
        metrics: list[ReconciliationMetric] = []
        for row in rows:
            dataset = str(row[1])
            expected_domain = self._recon_domains.get(dataset)
            if expected_domain is None:
                continue
            raw_domain = str(row[0]) if row[0] is not None else expected_domain
            domain = raw_domain if raw_domain in DOMAINS else expected_domain
            metrics.append(
                ReconciliationMetric(
                    domain=domain,
                    dataset=dataset,
                    difference=int(row[2]),
                    ok=(str(row[3]) == "ok"),
                )
            )
        return tuple(metrics)

    @staticmethod
    def _parse_dbt(rows: Sequence[Sequence[Any]]) -> tuple[DbtRunMetric, ...]:
        by_domain: dict[str, list[DqRecord]] = {}
        for row in rows:
            domain = str(row[0])
            if domain not in DOMAINS:
                continue
            by_domain.setdefault(domain, []).append(
                DqRecord(
                    run_id=str(row[1]),
                    node=str(row[2]),
                    resource_type=str(row[3]),
                    status=str(row[4]),
                    failures=int(row[5]) if row[5] is not None else None,
                    execution_seconds=float(row[6]) if row[6] is not None else 0.0,
                    message=str(row[7]) if row[7] is not None else None,
                )
            )
        metrics: list[DbtRunMetric] = []
        for domain in sorted(by_domain):
            summary = summarize_dq_results(by_domain[domain])
            warnings = summary.counts_by_status.get("warn", 0)
            metrics.append(
                DbtRunMetric(
                    domain=domain,
                    failures=len(summary.failing_nodes),
                    warnings=warnings,
                )
            )
        return tuple(metrics)

    @staticmethod
    def _parse_slas(rows: Sequence[Sequence[Any]]) -> tuple[SlaMetric, ...]:
        metrics: list[SlaMetric] = []
        for row in rows:
            dataset = str(row[1])
            expected_domain = SLA_DATASET_DOMAINS.get(dataset)
            if expected_domain is None:
                continue
            raw_domain = str(row[0]) if row[0] is not None else expected_domain
            domain = raw_domain if raw_domain in DOMAINS else expected_domain
            age = float(row[2]) if row[2] is not None else None
            limit = float(row[3])
            metrics.append(
                SlaMetric(
                    domain=domain,
                    dataset=dataset,
                    age_hours=age,
                    limit_hours=limit,
                    met=bool(row[4]),
                )
            )
        return tuple(metrics)

    @staticmethod
    def _parse_publications(
        pubs: Iterable[PublicationRecord],
        ref_now: datetime,
    ) -> tuple[PublicationMetric, ...]:
        allowed_tables = {g.qualified_name for g in ALL_GOLD_TABLES}
        metrics: list[PublicationMetric] = []
        for pub in sorted(pubs, key=lambda p: p.table_name):
            if pub.table_name not in allowed_tables:
                continue
            domain = pub.domain if pub.domain in DOMAINS else GOLD_TABLE_DOMAINS[pub.table_name]
            age = max(0.0, (ref_now - ensure_utc(pub.published_at)).total_seconds())
            metrics.append(
                PublicationMetric(
                    domain=domain,
                    table_name=pub.table_name,
                    age_seconds=age,
                    row_count=pub.row_count,
                )
            )
        return tuple(metrics)


@dataclass(frozen=True)
class CachedScrapeState:
    fetched_monotonic: float
    postgres_up: bool
    postgres_duration_seconds: float
    ops: OpsMetricsSnapshot | None
    stream: StreamStateSnapshot


class LedgerFlowMetricsCollector:
    """Custom Prometheus collector caching Postgres, Redpanda, and Trino reads for 30 seconds."""

    def __init__(
        self,
        *,
        ops_source: OpsMetricsSource,
        stream_prober: StreamMetricsProber | None = None,
        cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        products: Sequence[str] = DEFAULT_PRODUCTS,
        clock: Callable[[], float] = time.monotonic,
        now_fn: Callable[[], datetime] = utcnow,
    ) -> None:
        if cache_ttl_seconds < 0:
            raise ValueError("cache_ttl_seconds must be >= 0")
        self._ops_source = ops_source
        self._stream_prober = stream_prober
        self._cache_ttl = cache_ttl_seconds
        self._allowed_products = frozenset(products)
        self._recon_domains = build_recon_dataset_domains(products)
        self._allowed_gold = frozenset(g.qualified_name for g in ALL_GOLD_TABLES)
        self._clock = clock
        self._now_fn = now_fn
        self._lock = threading.Lock()
        self._cached: CachedScrapeState | None = None

    @classmethod
    def from_env(
        cls,
        *,
        cache_ttl_seconds: float = DEFAULT_CACHE_TTL_SECONDS,
        env_file: Path = Path(".env"),
    ) -> LedgerFlowMetricsCollector:
        stream_cfg = load_stream_settings(env_file)
        return cls(
            ops_source=PostgresOpsMetricsSource.from_env(env_file),
            stream_prober=StreamMetricsProber.from_env(env_file),
            cache_ttl_seconds=cache_ttl_seconds,
            products=stream_cfg.products,
        )

    def invalidate_cache(self) -> None:
        with self._lock:
            self._cached = None

    def _get_state(self) -> CachedScrapeState:
        with self._lock:
            now_mono = self._clock()
            if (
                self._cached is not None
                and self._cache_ttl > 0
                and (now_mono - self._cached.fetched_monotonic) < self._cache_ttl
            ):
                return self._cached

            wall_now = self._now_fn()
            t0 = self._clock()
            postgres_up = False
            ops_snap: OpsMetricsSnapshot | None = None
            try:
                ops_snap = self._ops_source.read_snapshot(now=wall_now)
                postgres_up = True
            except Exception as exc:
                log.warning("Postgres ops metrics scrape failed: %s", exc)
            pg_elapsed = max(0.0, self._clock() - t0)

            if self._stream_prober is not None:
                stream_snap = self._stream_prober.probe(now=wall_now)
            else:
                stream_snap = StreamStateSnapshot(redpanda_up=False, trino_up=False)

            state = CachedScrapeState(
                fetched_monotonic=self._clock(),
                postgres_up=postgres_up,
                postgres_duration_seconds=pg_elapsed,
                ops=ops_snap,
                stream=stream_snap,
            )
            self._cached = state
            return state

    def collect(self) -> Iterator[GaugeMetricFamily]:
        state = self._get_state()

        up_family = GaugeMetricFamily(
            "ledgerflow_exporter_up",
            "Whether each upstream telemetry source was reachable on the latest refresh (1=up, 0=down).",
            labels=("source",),
        )
        up_family.add_metric(("postgres",), 1.0 if state.postgres_up else 0.0)
        up_family.add_metric(("redpanda",), 1.0 if state.stream.redpanda_up else 0.0)
        up_family.add_metric(("trino",), 1.0 if state.stream.trino_up else 0.0)
        yield up_family

        dur_family = GaugeMetricFamily(
            "ledgerflow_exporter_scrape_duration_seconds",
            "Seconds spent probing each upstream telemetry source during the latest refresh.",
            labels=("source",),
        )
        dur_family.add_metric(("postgres",), state.postgres_duration_seconds)
        dur_family.add_metric(("redpanda",), state.stream.redpanda_duration_seconds)
        dur_family.add_metric(("trino",), state.stream.trino_duration_seconds)
        yield dur_family

        if state.postgres_up and state.ops is not None:
            yield from self._build_ops_families(state.ops)

        yield from self._build_stream_families(state.stream)

    def _build_ops_families(self, ops: OpsMetricsSnapshot) -> Iterator[GaugeMetricFamily]:
        status_family = GaugeMetricFamily(
            "ledgerflow_pipeline_last_run_status",
            "One-hot status of the latest recorded pipeline run per domain.",
            labels=("domain", "status"),
        )
        run_dur_family = GaugeMetricFamily(
            "ledgerflow_pipeline_last_run_duration_seconds",
            "Duration in seconds of the latest recorded pipeline run per domain.",
            labels=("domain",),
        )
        ok_age_family = GaugeMetricFamily(
            "ledgerflow_pipeline_last_success_age_seconds",
            "Seconds since the latest successful pipeline run finished per domain.",
            labels=("domain",),
        )
        late_family = GaugeMetricFamily(
            "ledgerflow_pipeline_run_late",
            "Whether a run of the domain passed its time limit and none has finished since (1=late, 0=on time).",
            labels=("domain",),
        )
        for run in ops.runs:
            if run.domain not in DOMAINS or run.status not in RUN_STATUSES:
                continue
            for candidate in ORDERED_RUN_STATUSES:
                status_family.add_metric(
                    (run.domain, candidate),
                    1.0 if run.status == candidate else 0.0,
                )
            run_dur_family.add_metric((run.domain,), run.duration_seconds)
            late_family.add_metric((run.domain,), 1.0 if run.late else 0.0)
            if run.last_success_age_seconds is not None:
                ok_age_family.add_metric((run.domain,), run.last_success_age_seconds)
        yield status_family
        yield run_dur_family
        yield ok_age_family
        yield late_family

        recon_diff_family = GaugeMetricFamily(
            "ledgerflow_reconciliation_difference_rows",
            "Signed row-count reconciliation difference of the latest check per dataset.",
            labels=("domain", "dataset"),
        )
        recon_ok_family = GaugeMetricFamily(
            "ledgerflow_reconciliation_ok",
            "Whether the latest row-count reconciliation check passed per dataset (1=ok, 0=failed).",
            labels=("domain", "dataset"),
        )
        for rec in ops.reconciliations:
            if rec.domain not in DOMAINS or rec.dataset not in self._recon_domains:
                continue
            recon_diff_family.add_metric((rec.domain, rec.dataset), float(rec.difference))
            recon_ok_family.add_metric((rec.domain, rec.dataset), 1.0 if rec.ok else 0.0)
        yield recon_diff_family
        yield recon_ok_family

        dbt_fail_family = GaugeMetricFamily(
            "ledgerflow_dbt_last_run_failures",
            "Failing, error, or skipped dbt node count of the latest dbt run per domain.",
            labels=("domain",),
        )
        dbt_warn_family = GaugeMetricFamily(
            "ledgerflow_dbt_last_run_warnings",
            "Warning dbt node count of the latest dbt run per domain.",
            labels=("domain",),
        )
        for dbt in ops.dbt_runs:
            if dbt.domain not in DOMAINS:
                continue
            dbt_fail_family.add_metric((dbt.domain,), float(dbt.failures))
            dbt_warn_family.add_metric((dbt.domain,), float(dbt.warnings))
        yield dbt_fail_family
        yield dbt_warn_family

        sla_age_family = GaugeMetricFamily(
            "ledgerflow_sla_age_hours",
            "Observed dataset age in hours from the latest SLA evaluation.",
            labels=("domain", "dataset"),
        )
        sla_limit_family = GaugeMetricFamily(
            "ledgerflow_sla_limit_hours",
            "Declared contract freshness SLA limit in hours per dataset.",
            labels=("domain", "dataset"),
        )
        sla_met_family = GaugeMetricFamily(
            "ledgerflow_sla_met",
            "Whether the latest freshness SLA evaluation met the contract limit (1=met, 0=missed).",
            labels=("domain", "dataset"),
        )
        for sla in ops.slas:
            if sla.domain not in DOMAINS or sla.dataset not in SLA_DATASET_DOMAINS:
                continue
            if sla.age_hours is not None:
                sla_age_family.add_metric((sla.domain, sla.dataset), sla.age_hours)
            sla_limit_family.add_metric((sla.domain, sla.dataset), sla.limit_hours)
            sla_met_family.add_metric((sla.domain, sla.dataset), 1.0 if sla.met else 0.0)
        yield sla_age_family
        yield sla_limit_family
        yield sla_met_family

        pub_age_family = GaugeMetricFamily(
            "ledgerflow_publication_age_seconds",
            "Age in seconds of the currently pinned published Iceberg snapshot per gold table.",
            labels=("domain", "table"),
        )
        pub_rows_family = GaugeMetricFamily(
            "ledgerflow_publication_row_count",
            "Verified row count of the currently pinned published snapshot per gold table.",
            labels=("domain", "table"),
        )
        for pub in ops.publications:
            if pub.domain not in DOMAINS or pub.table_name not in self._allowed_gold:
                continue
            pub_age_family.add_metric((pub.domain, pub.table_name), pub.age_seconds)
            pub_rows_family.add_metric((pub.domain, pub.table_name), float(pub.row_count))
        yield pub_age_family
        yield pub_rows_family

    def _build_stream_families(self, stream: StreamStateSnapshot) -> Iterator[GaugeMetricFamily]:
        if stream.redpanda_up and stream.topic_last_trade_ids:
            topic_family = GaugeMetricFamily(
                "ledgerflow_stream_topic_last_trade_id",
                "Highest trade_id observed at the tail of the Redpanda trades topic per product.",
                labels=("product",),
            )
            for prod, tid in sorted(stream.topic_last_trade_ids.items()):
                if prod in self._allowed_products:
                    topic_family.add_metric((prod,), float(tid))
            yield topic_family

        if stream.trino_up and stream.sink_tables_present:
            sink_family = GaugeMetricFamily(
                "ledgerflow_stream_sink_last_trade_id",
                "Highest trade_id stored in the Iceberg streaming sink table per product.",
                labels=("product",),
            )
            for prod, tid in sorted(stream.sink_last_trade_ids.items()):
                if prod in self._allowed_products:
                    sink_family.add_metric((prod,), float(tid))
            yield sink_family

            invalid_family = GaugeMetricFamily(
                "ledgerflow_stream_invalid_records",
                "Invalid streaming record counts recorded in sink_batches and quarantine.",
                labels=("table",),
            )
            if stream.batch_invalid_rows is not None:
                invalid_family.add_metric(("sink_batches",), float(stream.batch_invalid_rows))
            if stream.quarantine_rows is not None:
                invalid_family.add_metric(("quarantine",), float(stream.quarantine_rows))
            if stream.batch_invalid_rows is not None or stream.quarantine_rows is not None:
                yield invalid_family

            if stream.last_batch_age_seconds is not None:
                batch_age_family = GaugeMetricFamily(
                    "ledgerflow_stream_last_batch_age_seconds",
                    "Seconds elapsed since the last committed Spark Structured Streaming micro-batch.",
                )
                batch_age_family.add_metric((), stream.last_batch_age_seconds)
                yield batch_age_family


def _escape_label_value(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", "\\n").replace('"', '\\"')


def _fallback_generate_latest(collector: LedgerFlowMetricsCollector) -> bytes:
    lines: list[str] = []
    for family in collector.collect():
        lines.append(f"# HELP {family.name} {family.documentation}")
        lines.append(f"# TYPE {family.name} gauge")
        for sample in family.samples:
            name = sample[0]
            labels = sample[1]
            value = sample[2]
            if labels:
                rendered = ",".join(f'{k}="{_escape_label_value(v)}"' for k, v in labels.items())
                lines.append(f"{name}{{{rendered}}} {value}")
            else:
                lines.append(f"{name} {value}")
    return ("\n".join(lines) + "\n").encode("utf-8")


def render_metrics_text(collector: LedgerFlowMetricsCollector) -> bytes:
    """Render Prometheus exposition payload bytes for `collector`."""
    if _HAS_PROMETHEUS_CLIENT:
        registry = CollectorRegistry(auto_describe=False)
        registry.register(collector)  # type: ignore[arg-type]
        return generate_latest(registry)
    return _fallback_generate_latest(collector)


def build_wsgi_app(collector: LedgerFlowMetricsCollector) -> Callable[..., Iterable[bytes]]:
    """Build a WSGI application serving `/metrics` and `/healthz`."""
    if _HAS_PROMETHEUS_CLIENT:
        registry = CollectorRegistry(auto_describe=False)
        registry.register(collector)  # type: ignore[arg-type]
        metrics_app = make_wsgi_app(registry)
    else:

        def metrics_app(
            _environ: dict[str, Any],
            start_response: Callable[..., Any],
        ) -> list[bytes]:
            body = _fallback_generate_latest(collector)
            start_response(
                "200 OK",
                [
                    ("Content-Type", "text/plain; version=0.0.4; charset=utf-8"),
                    ("Content-Length", str(len(body))),
                ],
            )
            return [body]

    def app(environ: dict[str, Any], start_response: Callable[..., Any]) -> Iterable[bytes]:
        path = environ.get("PATH_INFO", "/")
        if path == "/healthz":
            body = b"ok\n"
            start_response(
                "200 OK",
                [
                    ("Content-Type", "text/plain; charset=utf-8"),
                    ("Content-Length", str(len(body))),
                ],
            )
            return [body]
        if path in ("/", "/metrics"):
            return metrics_app(environ, start_response)
        body = b"not found\n"
        start_response(
            "404 Not Found",
            [
                ("Content-Type", "text/plain; charset=utf-8"),
                ("Content-Length", str(len(body))),
            ],
        )
        return [body]

    return app
