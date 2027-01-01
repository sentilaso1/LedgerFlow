"""Unit tests with fakes for `ledgerflow.metrics.collect` and `ledgerflow.metrics.__main__`."""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from ledgerflow.metrics.__main__ import main as metrics_main
from ledgerflow.metrics.collect import (
    DbtRunMetric,
    DomainRunMetric,
    LedgerFlowMetricsCollector,
    OpsMetricsSnapshot,
    PostgresOpsMetricsSource,
    PublicationMetric,
    ReconciliationMetric,
    SlaMetric,
    build_wsgi_app,
    render_metrics_text,
)
from ledgerflow.metrics.stream import StreamMetricsProber, StreamStateSnapshot
from ledgerflow.ops.store import PostgresOpsStore
from scripts.drills.common import lookup_sample, parse_prometheus_samples

NOW = datetime(2026, 12, 29, 15, 0, 0, tzinfo=timezone.utc)


class _FakeClock:
    def __init__(self, initial: float = 100.0) -> None:
        self.t = initial

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class _FakeOpsSource:
    def __init__(self, snapshot: OpsMetricsSnapshot, *, fail: bool = False) -> None:
        self.snapshot = snapshot
        self.fail = fail
        self.calls = 0

    def read_snapshot(self, *, now: datetime) -> OpsMetricsSnapshot:
        del now
        self.calls += 1
        if self.fail:
            raise RuntimeError("postgres connection refused")
        return self.snapshot


class _FakeStreamProber(StreamMetricsProber):
    def __init__(self, snapshot: StreamStateSnapshot) -> None:
        super().__init__(warehouse_factory=lambda: None, bootstrap_servers=None)  # type: ignore[return-value]
        self.snapshot = snapshot
        self.calls = 0

    def probe(self, *, now: datetime | None = None) -> StreamStateSnapshot:
        del now
        self.calls += 1
        return self.snapshot


def _sample_ops_snapshot() -> OpsMetricsSnapshot:
    return OpsMetricsSnapshot(
        runs=(
            DomainRunMetric("fdic", "success", 71.5, 300.0),
            DomainRunMetric("macro", "failed", 12.0, 86400.0, late=True),
            DomainRunMetric("unbounded_domain", "failed", 1.0, None),
        ),
        reconciliations=(
            ReconciliationMetric("fdic", "financials", 0, True),
            ReconciliationMetric("fdic", "failures", -1, False),
            ReconciliationMetric("crypto", "coinbase_trades:BTC-USD", 0, True),
            ReconciliationMetric("fdic", "rogue_dataset_999", 5, False),
        ),
        dbt_runs=(
            DbtRunMetric("fdic", failures=0, warnings=2),
            DbtRunMetric("macro", failures=3, warnings=0),
        ),
        slas=(
            SlaMetric("crypto", "coinbase_trades", age_hours=0.25, limit_hours=1.0, met=True),
            SlaMetric("macro", "ecb_fx_daily", age_hours=None, limit_hours=120.0, met=False),
            SlaMetric("macro", "rogue_contract", age_hours=1.0, limit_hours=1.0, met=True),
        ),
        publications=(
            PublicationMetric("fdic", "marts.fct_bank_quarter", age_seconds=600.0, row_count=1_687_022),
            PublicationMetric("fdic", "marts.rogue_unbounded_view", age_seconds=10.0, row_count=1),
        ),
    )


def _sample_stream_snapshot(
    *,
    redpanda_up: bool = True,
    trino_up: bool = True,
) -> StreamStateSnapshot:
    return StreamStateSnapshot(
        redpanda_up=redpanda_up,
        trino_up=trino_up,
        topic_last_trade_ids={"BTC-USD": 7_620_000, "ETH-USD": 1_222_000, "ROGUE-PAIR": 99},
        sink_tables_present=True,
        sink_last_trade_ids={"BTC-USD": 7_619_950, "ETH-USD": 1_222_000, "ROGUE-PAIR": 99},
        batch_invalid_rows=2,
        quarantine_rows=2,
        last_batch_age_seconds=14.5,
        redpanda_duration_seconds=0.012,
        trino_duration_seconds=0.034,
    )


def test_collector_exposes_bounded_metrics_and_caches_for_30_seconds() -> None:
    clock = _FakeClock()
    ops_src = _FakeOpsSource(_sample_ops_snapshot())
    stream_pr = _FakeStreamProber(_sample_stream_snapshot())

    collector = LedgerFlowMetricsCollector(
        ops_source=ops_src,
        stream_prober=stream_pr,
        cache_ttl_seconds=30.0,
        clock=clock,
        now_fn=lambda: NOW,
    )

    text = render_metrics_text(collector).decode("utf-8")
    samples = parse_prometheus_samples(text)

    # All 3 upstream sources report UP.
    assert lookup_sample(samples, "ledgerflow_exporter_up", {"source": "postgres"}) == 1.0
    assert lookup_sample(samples, "ledgerflow_exporter_up", {"source": "redpanda"}) == 1.0
    assert lookup_sample(samples, "ledgerflow_exporter_up", {"source": "trino"}) == 1.0

    # Pipeline status one-hot gauges and duration.
    assert (
        lookup_sample(
            samples,
            "ledgerflow_pipeline_last_run_status",
            {"domain": "fdic", "status": "success"},
        )
        == 1.0
    )
    assert (
        lookup_sample(
            samples,
            "ledgerflow_pipeline_last_run_status",
            {"domain": "fdic", "status": "failed"},
        )
        == 0.0
    )
    assert (
        lookup_sample(
            samples,
            "ledgerflow_pipeline_last_run_status",
            {"domain": "macro", "status": "failed"},
        )
        == 1.0
    )
    assert (
        lookup_sample(samples, "ledgerflow_pipeline_last_run_duration_seconds", {"domain": "fdic"})
        == pytest.approx(71.5)
    )
    assert lookup_sample(samples, "ledgerflow_pipeline_run_late", {"domain": "fdic"}) == 0.0
    assert lookup_sample(samples, "ledgerflow_pipeline_run_late", {"domain": "macro"}) == 1.0

    # Reconciliation, dbt failures/warnings, SLA, and published snapshot age.
    assert (
        lookup_sample(
            samples,
            "ledgerflow_reconciliation_difference_rows",
            {"dataset": "failures", "domain": "fdic"},
        )
        == -1.0
    )
    assert (
        lookup_sample(
            samples,
            "ledgerflow_reconciliation_ok",
            {"dataset": "failures", "domain": "fdic"},
        )
        == 0.0
    )
    assert lookup_sample(samples, "ledgerflow_dbt_last_run_warnings", {"domain": "fdic"}) == 2.0
    assert lookup_sample(samples, "ledgerflow_dbt_last_run_failures", {"domain": "macro"}) == 3.0
    assert (
        lookup_sample(
            samples,
            "ledgerflow_sla_age_hours",
            {"dataset": "coinbase_trades", "domain": "crypto"},
        )
        == pytest.approx(0.25)
    )
    assert (
        lookup_sample(
            samples,
            "ledgerflow_sla_age_hours",
            {"dataset": "ecb_fx_daily", "domain": "macro"},
        )
        is None
    )
    assert (
        lookup_sample(samples, "ledgerflow_sla_met", {"dataset": "ecb_fx_daily", "domain": "macro"})
        == 0.0
    )
    assert (
        lookup_sample(
            samples,
            "ledgerflow_publication_age_seconds",
            {"domain": "fdic", "table": "marts.fct_bank_quarter"},
        )
        == pytest.approx(600.0)
    )

    # Stream metrics.
    assert (
        lookup_sample(samples, "ledgerflow_stream_topic_last_trade_id", {"product": "BTC-USD"})
        == 7_620_000.0
    )
    assert (
        lookup_sample(samples, "ledgerflow_stream_sink_last_trade_id", {"product": "BTC-USD"})
        == 7_619_950.0
    )
    assert lookup_sample(samples, "ledgerflow_stream_invalid_records", {"table": "quarantine"}) == 2.0
    assert lookup_sample(samples, "ledgerflow_stream_last_batch_age_seconds") == pytest.approx(14.5)

    # Bounded label sets: rogue domains, datasets, tables, and products must never appear.
    assert "unbounded_domain" not in text
    assert "rogue_dataset_999" not in text
    assert "rogue_contract" not in text
    assert "rogue_unbounded_view" not in text
    assert "ROGUE-PAIR" not in text

    # Cache hit within 30 seconds avoids re-querying backends.
    assert ops_src.calls == 1
    assert stream_pr.calls == 1
    clock.advance(15.0)
    render_metrics_text(collector)
    clock.advance(14.9)
    render_metrics_text(collector)
    assert ops_src.calls == 1
    assert stream_pr.calls == 1

    # Cache expires at >= 30 seconds and triggers a fresh backend read.
    clock.advance(0.2)
    render_metrics_text(collector)
    assert ops_src.calls == 2
    assert stream_pr.calls == 2


def test_collector_keeps_serving_when_postgres_or_stream_sources_are_down() -> None:
    ops_src = _FakeOpsSource(_sample_ops_snapshot(), fail=True)
    stream_pr = _FakeStreamProber(_sample_stream_snapshot(redpanda_up=True, trino_up=False))
    collector = LedgerFlowMetricsCollector(
        ops_source=ops_src,
        stream_prober=stream_pr,
        cache_ttl_seconds=0.0,
        now_fn=lambda: NOW,
    )

    text = render_metrics_text(collector).decode("utf-8")
    samples = parse_prometheus_samples(text)

    assert lookup_sample(samples, "ledgerflow_exporter_up", {"source": "postgres"}) == 0.0
    assert lookup_sample(samples, "ledgerflow_exporter_up", {"source": "redpanda"}) == 1.0
    assert lookup_sample(samples, "ledgerflow_exporter_up", {"source": "trino"}) == 0.0

    # Down sources omit stale business metrics while healthy Redpanda metrics keep serving.
    assert "ledgerflow_reconciliation_ok" not in text
    assert "ledgerflow_stream_sink_last_trade_id" not in text
    assert (
        lookup_sample(samples, "ledgerflow_stream_topic_last_trade_id", {"product": "BTC-USD"})
        == 7_620_000.0
    )


def test_postgres_ops_metrics_source_handles_unmigrated_and_populated_schema() -> None:
    responses: list[tuple[Any, list[Sequence[Any]]]] = []

    class _FakeCursor:
        def __init__(self) -> None:
            self._one: Any = None
            self._all: list[Sequence[Any]] = []

        def execute(self, sql: str, _params: Any = None) -> None:
            if "to_regclass" in sql or responses:
                self._one, self._all = responses.pop(0)

        def fetchone(self) -> Any:
            return self._one

        def fetchall(self) -> list[Sequence[Any]]:
            return self._all

        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

        def __enter__(self) -> _FakeConn:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    store = PostgresOpsStore("postgresql://localhost/ledgerflow", connect_fn=lambda _dsn: _FakeConn())
    source = PostgresOpsMetricsSource(store)

    # 1. Fresh Postgres before `ops` schema migration returns empty snapshot without error.
    responses.append(((None,), []))
    empty_snap = source.read_snapshot(now=NOW)
    assert empty_snap == OpsMetricsSnapshot()

    # 2. Populated `ops` schema rows parse and bound labels cleanly.
    t_start = NOW - timedelta(seconds=90)
    t_end = NOW - timedelta(seconds=30)
    pub_at = NOW - timedelta(minutes=10)
    responses.extend(
        [
            (("ops.pipeline_runs",), []),
            (
                None,
                [
                    ("fdic", "success", t_start, t_end, t_end),
                    ("rogue", "success", t_start, t_end, None),
                ],
            ),
            (None, [(None, "failures", -2, "failed"), ("fdic", "bad_ds", 1, "failed")]),
            (
                None,
                [
                    ("fdic", "r1", "model.a", "model", "success", None, 1.5, None),
                    ("fdic", "r1", "test.b", "test", "warn", 1, 0.2, "warn"),
                    ("fdic", "r1", "test.c", "test", "fail", 3, 0.3, "3 rows"),
                ],
            ),
            (None, [("crypto", "coinbase_trades", "0.5000", "1", True)]),
            (("ops.late_runs",), []),
            (None, [("fdic",)]),
            (
                None,
                [
                    (1, "r1", "fdic", "marts.fct_bank_quarter", 99, 1687022, "publish", pub_at),
                    (2, "r1", "fdic", "marts.unbounded", 10, 5, "publish", pub_at),
                ],
            ),
        ]
    )
    snap = source.read_snapshot(now=NOW)
    assert len(snap.runs) == 1
    assert snap.runs[0].duration_seconds == pytest.approx(60.0)
    assert snap.runs[0].last_success_age_seconds == pytest.approx(30.0)
    assert snap.runs[0].late is True
    assert snap.reconciliations == (ReconciliationMetric("fdic", "failures", -2, False),)
    assert snap.dbt_runs == (DbtRunMetric("fdic", failures=1, warnings=1),)
    assert snap.slas == (SlaMetric("crypto", "coinbase_trades", 0.5, 1.0, True),)
    assert snap.publications == (
        PublicationMetric("fdic", "marts.fct_bank_quarter", 600.0, 1_687_022),
    )


def test_wsgi_endpoints_and_cli_once_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    ops_src = _FakeOpsSource(_sample_ops_snapshot())
    collector = LedgerFlowMetricsCollector(
        ops_source=ops_src,
        stream_prober=_FakeStreamProber(_sample_stream_snapshot()),
        cache_ttl_seconds=30.0,
        now_fn=lambda: NOW,
    )
    app = build_wsgi_app(collector)

    statuses: list[str] = []

    def start_response(status: str, _headers: Any, _exc: Any = None) -> None:
        statuses.append(status)

    # /healthz responds 200 without scraping upstream databases.
    health_body = b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": "/healthz"}, start_response))
    assert statuses[-1].startswith("200")
    assert health_body == b"ok\n"
    assert ops_src.calls == 0

    # /metrics triggers scrape and returns exposition text.
    metrics_body = b"".join(
        app({"REQUEST_METHOD": "GET", "PATH_INFO": "/metrics", "QUERY_STRING": ""}, start_response)
    )
    assert statuses[-1].startswith("200")
    assert b"ledgerflow_exporter_up" in metrics_body
    assert ops_src.calls == 1

    # Unknown path returns 404.
    b"".join(app({"REQUEST_METHOD": "GET", "PATH_INFO": "/nope"}, start_response))
    assert statuses[-1].startswith("404")

    # CLI `--once` writes metrics to stdout and exits 0; invalid flags exit 2.
    buf = io.StringIO()
    monkeypatch.setattr("sys.stdout", buf)
    assert metrics_main(["--once"], collector=collector) == 0
    assert "ledgerflow_exporter_up" in buf.getvalue()
    assert metrics_main(["--port", "0"], collector=collector) == 2
    assert metrics_main(["--cache-ttl", "-5"], collector=collector) == 2
