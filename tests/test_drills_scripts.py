"""Unit tests with fakes for all four failure drill scripts under `scripts/drills/`."""

from __future__ import annotations

import io
from collections.abc import Sequence
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from ledgerflow.metrics.collect import OpsMetricsSnapshot
from ledgerflow.ops.domains import get_domain
from ledgerflow.ops.store import (
    DqRecord,
    PipelineRun,
    PublicationRecord,
    ReconciliationRecord,
    SlaRecord,
)
from ledgerflow.ops.warehouse import ManifestDatasetStat
from scripts.drills import catalog_down, common, missing_row, poison_message, sink_crash
from scripts.drills.common import CommandResult, ComposeClient
from scripts.drills.poison_message import DeadLetter, IsolatedNamespaceCounts

NOW = datetime(2026, 12, 29, 17, 0, 0, tzinfo=timezone.utc)


class _FakeDrillOpsStore:
    def __init__(self) -> None:
        self.migrated = False
        self.runs: dict[str, PipelineRun] = {}
        self.recon: dict[tuple[str, str], ReconciliationRecord] = {}
        self.dq: dict[tuple[str, str], DqRecord] = {}
        self.sla: dict[tuple[str, str], SlaRecord] = {}
        self.current_pubs: dict[str, PublicationRecord] = {
            "marts.fct_bank_failure": PublicationRecord(
                run_id="seed",
                domain="fdic",
                table_name="marts.fct_bank_failure",
                snapshot_id=701,
                row_count=4120,
                reason="publish",
                published_at=NOW - timedelta(hours=1),
                id=1,
            )
        }

    def migrate(self) -> None:
        self.migrated = True

    def start_run(self, run_id: str, domain: str, trigger: str, started_at: datetime) -> PipelineRun:
        run = PipelineRun(run_id, domain, trigger, "running", started_at)
        self.runs[run_id] = run
        return run

    def finish_run(
        self, run_id: str, status: str, finished_at: datetime, error: str | None = None
    ) -> PipelineRun:
        prev = self.runs[run_id]
        done = PipelineRun(
            prev.run_id,
            prev.domain,
            prev.trigger,
            status,
            prev.started_at,
            finished_at,
            error,
        )
        self.runs[run_id] = done
        return done

    def get_run(self, run_id: str) -> PipelineRun | None:
        return self.runs.get(run_id)

    def last_successful_run_at(self, domain: str) -> datetime | None:
        del domain
        return NOW

    def other_active_runs(self, run_id: str, since: datetime) -> list[str]:
        del run_id, since
        return []

    def latest_finished_status(self, domain: str) -> str | None:
        del domain
        return "success"

    def upsert_reconciliation_results(self, records: Sequence[ReconciliationRecord]) -> None:
        for rec in records:
            self.recon[(rec.run_id, rec.dataset)] = rec

    def get_reconciliation_results(self, run_id: str) -> list[ReconciliationRecord]:
        return [v for (rid, _), v in sorted(self.recon.items()) if rid == run_id]

    def upsert_dq_results(self, records: Sequence[DqRecord]) -> None:
        for rec in records:
            self.dq[(rec.run_id, rec.node)] = rec

    def get_dq_results(self, run_id: str) -> list[DqRecord]:
        rows = [v for (rid, _), v in sorted(self.dq.items()) if rid == run_id]
        if rows:
            return rows
        return [DqRecord(run_id, "model.ledgerflow.fct_bank_failure", "model", "success", None, 1.0, None)]

    def upsert_sla_results(self, records: Sequence[SlaRecord]) -> None:
        for rec in records:
            self.sla[(rec.run_id, rec.dataset)] = rec

    def get_sla_results(self, run_id: str) -> list[SlaRecord]:
        return [v for (rid, _), v in sorted(self.sla.items()) if rid == run_id]

    def record_publications(self, records: Sequence[PublicationRecord]) -> None:
        for rec in records:
            self.current_pubs[rec.table_name] = rec

    def get_run_publications(self, run_id: str) -> list[PublicationRecord]:
        del run_id
        return []

    def get_current_publications(self) -> dict[str, PublicationRecord]:
        return dict(self.current_pubs)


class _FakeMissingRowWarehouse:
    def __init__(self) -> None:
        self.manifests = {
            spec.dataset: ManifestDatasetStat(spec.dataset, 1, 100, NOW)
            for spec in get_domain("fdic").reconcile_datasets
        }
        self.counts: dict[tuple[str, str], int] = {}
        for spec in get_domain("fdic").reconcile_datasets:
            self.counts[("bronze", spec.bronze_table)] = 100
            self.counts[("silver", spec.silver_table)] = 100
            self.counts[("quarantine", spec.quarantine_table)] = 0
        self.rows: set[str] = {f"row-{i}" for i in range(100)}
        self.backup: set[str] | None = None

    def manifest_dataset_stats(self, datasets: Sequence[str]) -> dict[str, ManifestDatasetStat]:
        return {d: self.manifests[d] for d in datasets if d in self.manifests}

    def table_count(self, schema: str, table: str) -> int:
        if (schema, table) == ("silver", "fdic_failures"):
            return len(self.rows)
        if (schema, table) == ("silver", "drill_backup_fdic_failures"):
            return len(self.backup or set())
        return self.counts.get((schema, table), 0)

    def table_exists(self, schema: str, table: str) -> bool:
        if (schema, table) == ("silver", "drill_backup_fdic_failures"):
            return self.backup is not None
        return (schema, table) == ("silver", "fdic_failures")

    def pick_target_row_id(self) -> str:
        return sorted(self.rows)[0]

    def backup_single_row(self, row_id: str) -> int:
        self.backup = {row_id} if row_id in self.rows else set()
        return len(self.backup)

    def delete_single_row(self, row_id: str) -> None:
        self.rows.discard(row_id)

    def restore_from_backup(self, row_id: str) -> None:
        if self.backup and row_id in self.backup:
            self.rows.add(row_id)

    def drop_backup_table(self) -> None:
        self.backup = None

    def max_value(self, schema: str, table: str, column: str) -> Any:
        del schema, table, column
        return None

    def crypto_product_counts(self) -> list[tuple[str, int, int]]:
        return []

    def crypto_invalid_counts(self) -> tuple[int, int]:
        return (0, 0)

    def current_snapshot_id(self, schema: str, table: str) -> int | None:
        del schema, table
        return 701

    def snapshot_row_count(self, schema: str, table: str, snapshot_id: int) -> int:
        del schema, table, snapshot_id
        return 100

    def ensure_published_schema(self) -> None:
        return None

    def create_published_view(self, gold: Any, snapshot_id: int) -> None:
        del gold, snapshot_id

    def published_view_row_count(self, gold: Any) -> int:
        del gold
        return 100

    def optimize_table(self, schema: str, table: str) -> None:
        del schema, table

    def expire_snapshots(self, schema: str, table: str, retention_days: int) -> None:
        del schema, table, retention_days


class _StatefulComposeRunner:
    def __init__(self, running: set[str]) -> None:
        self.running = set(running)

    def run(
        self,
        args: Sequence[str],
        *,
        check: bool = True,
        timeout: float = 120.0,
    ) -> CommandResult:
        del check, timeout
        argv = tuple(str(a) for a in args)
        if "ps" in argv:
            return CommandResult(argv, 0, "\n".join(sorted(self.running)) + "\n", "")
        if "stop" in argv or "kill" in argv:
            self.running.discard(argv[-1])
        elif "start" in argv:
            self.running.add(argv[-1])
        return CommandResult(argv, 0, "", "")


def test_all_drill_clis_refuse_without_yes() -> None:
    assert missing_row.main([]) == common.REFUSE_EXIT_CODE
    assert sink_crash.main([]) == common.REFUSE_EXIT_CODE
    assert poison_message.main([]) == common.REFUSE_EXIT_CODE
    assert catalog_down.main([]) == common.REFUSE_EXIT_CODE
    assert poison_message.main(["--topic", "coinbase.matches"]) == common.REFUSE_EXIT_CODE
    assert poison_message.main(["--namespace", "stream"]) == common.REFUSE_EXIT_CODE


def test_missing_row_drill_detects_mismatch_holds_publish_and_restores() -> None:
    store = _FakeDrillOpsStore()
    wh = _FakeMissingRowWarehouse()
    out = io.StringIO()
    err = io.StringIO()

    rc = missing_row.run_missing_row_drill(
        yes=True,
        store=store,
        warehouse=wh,
        now_fn=lambda: NOW,
        out=out,
        err=err,
    )

    assert rc == 0, err.getvalue()
    assert len(wh.rows) == 100
    assert wh.backup is None
    assert store.current_pubs["marts.fct_bank_failure"].snapshot_id == 701
    output = out.getvalue()
    assert "PASS [missing_row]" in output
    assert "| silver.fdic_failures rows | 100    | 100   |" in output


def test_sink_crash_drill_detects_stall_and_verifies_zero_duplicates() -> None:
    runner = _StatefulComposeRunner({"spark-stream", "redpanda"})
    compose = ComposeClient(runner=runner)
    clock = {"t": 0.0, "wall": NOW}

    class _FakeSinkWh:
        def __init__(self) -> None:
            self.committed_at = NOW - timedelta(seconds=5)
            self.batch_id = 10
            self.rows = 5000

        def table_exists(self, schema: str, table: str) -> bool:
            return (schema, table) in {("stream", "coinbase_trades"), ("stream", "sink_batches")}

        def stream_integrity_counts(self) -> tuple[int, int, int, int]:
            return (self.rows, 0, 0, self.batch_id)

        def stream_max_trade_ids(self) -> dict[str, int]:
            return {"BTC-USD": self.rows}

        def crypto_invalid_counts(self) -> tuple[int, int]:
            return (0, 0)

        def max_value(self, schema: str, table: str, column: str) -> Any:
            del schema, table, column
            return self.committed_at

    wh = _FakeSinkWh()

    def _sleep(seconds: float) -> None:
        clock["t"] += seconds
        clock["wall"] = clock["wall"] + timedelta(seconds=seconds)
        if "spark-stream" in runner.running:
            wh.batch_id += 1
            wh.rows += 25
            wh.committed_at = clock["wall"]

    out = io.StringIO()
    err = io.StringIO()
    rc = sink_crash.run_sink_crash_drill(
        yes=True,
        compose=compose,
        warehouse=wh,  # type: ignore[arg-type]
        hold_seconds=35.0,
        now_fn=lambda: clock["wall"],
        clock_fn=lambda: clock["t"],
        sleep_fn=_sleep,
        out=out,
        err=err,
    )

    assert rc == 0, err.getvalue()
    assert "spark-stream" in runner.running
    assert "PASS [sink_crash]" in out.getvalue()


REASONS = ("missing_or_invalid:product_id,trade_id,trade_time,price,size", "missing_or_invalid:price")


@pytest.mark.parametrize("damage", [b"", b" "])
def test_poison_message_drill_uses_isolated_targets_and_cleans_up(damage: bytes) -> None:
    class _FakePoisonBackend:
        def __init__(self) -> None:
            self.topics: set[str] = set()
            self.namespaces: set[str] = set()
            self.cleaned = False

        def prod_stream_counts(self) -> tuple[int | None, int | None]:
            return (8_839_085, 0)

        def namespace_exists(self, namespace: str) -> bool:
            return namespace in self.namespaces

        def topic_exists(self, topic: str) -> bool:
            return topic in self.topics

        def create_topic_and_publish(
            self, topic: str, payloads: Sequence[tuple[bytes, bytes]]
        ) -> None:
            assert topic.startswith("drill.poison.")
            assert len(payloads) == 4
            self.topics.add(topic)
            self.payloads = payloads

        def start_isolated_sink(self, *, container_name: str, topic: str, namespace: str) -> None:
            assert container_name.startswith("ledgerflow-drill-poison-")
            assert topic in self.topics
            assert namespace.startswith("drill_poison_")
            self.namespaces.add(namespace)

        def read_isolated_counts(self, namespace: str) -> IsolatedNamespaceCounts | None:
            assert namespace in self.namespaces
            return IsolatedNamespaceCounts(
                valid_rows=2,
                quarantine_rows=2,
                batch_invalid_rows=2,
                reasons=REASONS,
            )

        def read_dead_letters(self, topic: str) -> tuple[DeadLetter, ...]:
            assert topic in self.topics
            # the first record twice, as after a repeated batch
            return tuple(DeadLetter(o, REASONS[i], self.payloads[o][1] + damage) for i, o in ((0, 1), (0, 1), (1, 3)))

        def cleanup(self, *, container_name: str, topic: str, namespace: str) -> None:
            del container_name
            self.topics.discard(topic)
            self.namespaces.discard(namespace)
            self.cleaned = True

    backend = _FakePoisonBackend()
    out = io.StringIO()
    err = io.StringIO()
    rc = poison_message.run_poison_message_drill(
        yes=True,
        backend=backend,
        sleep_fn=lambda _s: None,
        out=out,
        err=err,
    )

    assert rc == (1 if damage else 0), err.getvalue()
    assert backend.cleaned is True
    assert backend.topics == set()
    assert backend.namespaces == set()
    if damage:
        assert "2 poison payloads unchanged" in err.getvalue()
    else:
        assert "PASS [poison_message]" in out.getvalue()


def test_catalog_down_drill_verifies_exporter_partial_degradation_and_recovery() -> None:
    runner = _StatefulComposeRunner({"iceberg-rest", "trino", "postgres"})
    compose = ComposeClient(runner=runner)
    store = _FakeDrillOpsStore()

    class _FakeOpsSrc:
        def read_snapshot(self, *, now: datetime) -> OpsMetricsSnapshot:
            del now
            return OpsMetricsSnapshot()

    class _CatalogBoundWh:
        def table_exists(self, schema: str, table: str) -> bool:
            del schema, table
            if "iceberg-rest" not in runner.running:
                raise RuntimeError("Catalog REST endpoint connection refused")
            return False

    out = io.StringIO()
    err = io.StringIO()
    rc = catalog_down.run_catalog_down_drill(
        yes=True,
        compose=compose,
        store=store,
        ops_source=_FakeOpsSrc(),
        warehouse_factory=lambda: _CatalogBoundWh(),  # type: ignore[return-value]
        sleep_fn=lambda _s: None,
        out=out,
        err=err,
    )

    assert rc == 0, err.getvalue()
    assert "iceberg-rest" in runner.running
    assert "PASS [catalog_down]" in out.getvalue()
