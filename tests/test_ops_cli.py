from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pytest

from ledgerflow.ops import late
from ledgerflow.ops.__main__ import main
from ledgerflow.ops.domains import GoldTable, get_domain
from ledgerflow.ops.store import (
    DqRecord,
    PipelineRun,
    PostgresOpsStore,
    PublicationRecord,
    ReconciliationRecord,
    SlaRecord,
)
from ledgerflow.ops.warehouse import ManifestDatasetStat

NOW = datetime(2026, 12, 29, 18, 0, 0, tzinfo=timezone.utc)


class _InMemoryOpsStore:
    def __init__(self) -> None:
        self.migrated = False
        self.runs: dict[str, PipelineRun] = {}
        self.recon: dict[tuple[str, str], ReconciliationRecord] = {}
        self.dq: dict[tuple[str, str], DqRecord] = {}
        self.sla: dict[tuple[str, str], SlaRecord] = {}
        self.pubs: dict[tuple[str, str, str], PublicationRecord] = {}
        self._next_pub_id = 1
        self.late: dict[tuple[str, str], int] = {}

    def migrate(self) -> None:
        self.migrated = True

    def start_run(
        self, run_id: str, domain: str, trigger: str, started_at: datetime
    ) -> PipelineRun:
        run = PipelineRun(run_id, domain, trigger, "running", started_at)
        self.runs[run_id] = run
        return run

    def finish_run(
        self, run_id: str, status: str, finished_at: datetime, error: str | None = None
    ) -> PipelineRun:
        prev = self.runs.get(run_id)
        if prev is None:
            raise KeyError(f"unknown run_id: {run_id!r}")
        updated = PipelineRun(
            run_id=prev.run_id,
            domain=prev.domain,
            trigger=prev.trigger,
            status=status,
            started_at=prev.started_at,
            finished_at=finished_at,
            error=error,
        )
        self.runs[run_id] = updated
        return updated

    def get_run(self, run_id: str) -> PipelineRun | None:
        return self.runs.get(run_id)

    def last_successful_run_at(self, domain: str) -> datetime | None:
        times = [
            r.finished_at
            for r in self.runs.values()
            if r.domain == domain and r.status == "success" and r.finished_at is not None
        ]
        return max(times) if times else None

    def other_active_runs(self, run_id: str, since: datetime) -> list[str]:
        return [
            r.run_id
            for r in self.runs.values()
            if r.status == "running" and r.run_id != run_id and r.domain != "crypto" and r.started_at > since
        ]

    def latest_finished_status(self, domain: str) -> str | None:
        done = [r for r in self.runs.values() if r.domain == domain and r.finished_at is not None]
        return max(done, key=lambda r: r.finished_at).status if done else None

    def record_late_run(self, domain: str, airflow_run_id: str, limit_minutes: int, recorded_at: datetime) -> None:
        self.late.setdefault((domain, airflow_run_id), limit_minutes)

    def upsert_reconciliation_results(self, records: Sequence[ReconciliationRecord]) -> None:
        for rec in records:
            self.recon[(rec.run_id, rec.dataset)] = rec

    def get_reconciliation_results(self, run_id: str) -> list[ReconciliationRecord]:
        return [v for (rid, _), v in sorted(self.recon.items()) if rid == run_id]

    def upsert_dq_results(self, records: Sequence[DqRecord]) -> None:
        for rec in records:
            self.dq[(rec.run_id, rec.node)] = rec

    def get_dq_results(self, run_id: str) -> list[DqRecord]:
        return [v for (rid, _), v in sorted(self.dq.items()) if rid == run_id]

    def upsert_sla_results(self, records: Sequence[SlaRecord]) -> None:
        for rec in records:
            self.sla[(rec.run_id, rec.dataset)] = rec

    def get_sla_results(self, run_id: str) -> list[SlaRecord]:
        return [v for (rid, _), v in sorted(self.sla.items()) if rid == run_id]

    def record_publications(self, records: Sequence[PublicationRecord]) -> None:
        for rec in records:
            key = (rec.run_id, rec.table_name, rec.reason)
            existing = self.pubs.get(key)
            pub_id = existing.id if existing and existing.id is not None else self._next_pub_id
            if existing is None:
                self._next_pub_id += 1
            self.pubs[key] = PublicationRecord(
                id=pub_id,
                run_id=rec.run_id,
                domain=rec.domain,
                table_name=rec.table_name,
                snapshot_id=rec.snapshot_id,
                row_count=rec.row_count,
                reason=rec.reason,
                published_at=rec.published_at,
            )

    def get_run_publications(self, run_id: str) -> list[PublicationRecord]:
        return [v for (rid, _, _), v in sorted(self.pubs.items()) if rid == run_id]

    def get_current_publications(self) -> dict[str, PublicationRecord]:
        latest: dict[str, PublicationRecord] = {}
        for pub in self.pubs.values():
            prev = latest.get(pub.table_name)
            if prev is None or (pub.published_at, pub.id or 0) > (prev.published_at, prev.id or 0):
                latest[pub.table_name] = pub
        return latest


class _InMemoryWarehouse:
    def __init__(self) -> None:
        self.manifests: dict[str, ManifestDatasetStat] = {}
        self.counts: dict[tuple[str, str], int] = {}
        self.max_vals: dict[tuple[str, str, str], Any] = {}
        self.snaps: dict[tuple[str, str], int] = {}
        self.snap_counts: dict[tuple[str, str, int], int] = {}
        self.views: dict[str, int] = {}
        self.crypto_products: list[tuple[str, int, int]] = []
        self.crypto_invalid: tuple[int, int] = (0, 0)

    def manifest_dataset_stats(self, datasets: Sequence[str]) -> dict[str, ManifestDatasetStat]:
        return {d: self.manifests[d] for d in datasets if d in self.manifests}

    def table_count(self, schema: str, table: str) -> int:
        return self.counts.get((schema, table), 0)

    def max_value(self, schema: str, table: str, column: str) -> Any:
        return self.max_vals.get((schema, table, column))

    def crypto_product_counts(self) -> list[tuple[str, int, int]]:
        return list(self.crypto_products)

    def crypto_invalid_counts(self) -> tuple[int, int]:
        return self.crypto_invalid

    def current_snapshot_id(self, schema: str, table: str) -> int | None:
        return self.snaps.get((schema, table))

    def snapshot_row_count(self, schema: str, table: str, snapshot_id: int) -> int:
        return self.snap_counts[(schema, table, snapshot_id)]

    def ensure_published_schema(self) -> None:
        return None

    def create_published_view(self, gold: GoldTable, snapshot_id: int) -> None:
        self.views[gold.name] = snapshot_id

    def published_view_row_count(self, gold: GoldTable) -> int:
        snap = self.views[gold.name]
        return self.snap_counts[(gold.schema, gold.name, snap)]

    def table_exists(self, schema: str, table: str) -> bool:
        del schema, table
        return True

    def optimize_table(self, schema: str, table: str) -> None:
        del schema, table

    def expire_snapshots(self, schema: str, table: str, retention_days: int) -> None:
        del schema, table, retention_days


def _seed_fdic_warehouse() -> _InMemoryWarehouse:
    wh = _InMemoryWarehouse()
    fdic = get_domain("fdic")
    for spec in fdic.reconcile_datasets:
        wh.manifests[spec.dataset] = ManifestDatasetStat(spec.dataset, 1, 100, NOW)
        wh.counts[("bronze", spec.bronze_table)] = 100
        wh.counts[("silver", spec.silver_table)] = 98
        wh.counts[("quarantine", spec.quarantine_table)] = 2
    for idx, gold in enumerate(fdic.gold_tables, start=1):
        snap = 5000 + idx
        wh.snaps[(gold.schema, gold.name)] = snap
        wh.snap_counts[(gold.schema, gold.name, snap)] = 98
    return wh


def test_cli_end_to_end_lifecycle_and_idempotent_retries(tmp_path: Path):
    store = _InMemoryOpsStore()
    wh = _seed_fdic_warehouse()

    results_path = tmp_path / "run_results.json"
    results_path.write_text(
        json.dumps(
            {
                "results": [
                    {
                        "unique_id": "model.ledgerflow.fct_bank_quarter",
                        "status": "success",
                        "execution_time": 3.0,
                    },
                    {
                        "unique_id": "test.ledgerflow.merger_warn",
                        "status": "warn",
                        "failures": 2,
                        "execution_time": 0.2,
                    },
                ]
            }
        ),
        encoding="utf-8",
    )

    assert main(["migrate"], store=store, warehouse=wh, now=NOW) == 0
    assert store.migrated is True

    # Run each task twice to verify idempotency on retry.
    for _ in range(2):
        assert (
            main(
                ["start-run", "--run-id", "r-100", "--domain", "fdic", "--trigger", "scheduled"],
                store=store,
                warehouse=wh,
                now=NOW,
            )
            == 0
        )
        assert (
            main(
                ["record-dbt", "--run-id", "r-100", "--results", str(results_path)],
                store=store,
                warehouse=wh,
                now=NOW,
            )
            == 0
        )
        assert (
            main(
                ["reconcile", "--run-id", "r-100", "--domain", "fdic"],
                store=store,
                warehouse=wh,
                now=NOW,
            )
            == 0
        )
        assert (
            main(
                ["publish", "--run-id", "r-100", "--domain", "fdic"],
                store=store,
                warehouse=wh,
                now=NOW,
            )
            == 0
        )
        assert (
            main(
                ["sla", "--run-id", "r-100", "--domain", "fdic"],
                store=store,
                warehouse=wh,
                now=NOW,
            )
            == 0
        )
        assert (
            main(
                ["finish-run", "--run-id", "r-100", "--status", "success"],
                store=store,
                warehouse=wh,
                now=NOW + timedelta(seconds=30),
            )
            == 0
        )

    assert len(store.runs) == 1
    assert len(store.get_dq_results("r-100")) == 2
    assert len(store.get_reconciliation_results("r-100")) == 6
    published = {p.table_name for p in store.get_run_publications("r-100")}
    # The table shared with the macro domain waits for that domain's first good run.
    assert published == {g.qualified_name for g in get_domain("fdic").gold_tables} - {"ds.bank_failure_features_macro"}
    assert len(store.get_sla_results("r-100")) == 6

    out_dir = tmp_path / "out"
    assert (
        main(
            ["report", "--run-id", "r-100", "--out", str(out_dir)],
            store=store,
            warehouse=wh,
            now=NOW + timedelta(seconds=30),
        )
        == 0
    )
    assert (out_dir / "r-100.json").is_file()
    assert (out_dir / "r-100.md").is_file()

    assert (
        main(
            ["maintenance", "--retention-days", "7"],
            store=store,
            warehouse=wh,
            now=NOW + timedelta(seconds=60),
        )
        == 0
    )


def test_cli_failure_and_strict_sla_and_usage_exit_codes(tmp_path: Path):
    store = _InMemoryOpsStore()
    wh = _InMemoryWarehouse()

    # Usage errors must exit 2.
    assert main([], store=store, warehouse=wh, now=NOW) == 2
    assert main(["unknown-cmd"], store=store, warehouse=wh, now=NOW) == 2
    assert (
        main(
            ["start-run", "--run-id", "r1", "--domain", "not_a_domain", "--trigger", "manual"],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 2
    )
    assert (
        main(
            ["finish-run", "--run-id", "r1", "--status", "running"],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 2
    )
    assert main(["maintenance", "--retention-days", "0"], store=store, warehouse=wh, now=NOW) == 2
    assert (
        main(
            ["start-run", "--run-id", "   ", "--domain", "fdic", "--trigger", "manual"],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 2
    )

    # Start a macro run whose dbt step fails and whose SLA is missed.
    assert (
        main(
            ["start-run", "--run-id", "r-fail", "--domain", "macro", "--trigger", "manual"],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 0
    )
    bad_dbt = tmp_path / "bad_results.json"
    bad_dbt.write_text(
        json.dumps({"results": [{"unique_id": "test.ledgerflow.t", "status": "fail", "failures": 1}]}),
        encoding="utf-8",
    )
    assert (
        main(
            ["record-dbt", "--run-id", "r-fail", "--results", str(bad_dbt)],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 1
    )
    # Reconcile fails because warehouse has no ok manifests.
    assert (
        main(
            ["reconcile", "--run-id", "r-fail", "--domain", "macro"],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 1
    )
    # Publish refuses and exits 1.
    assert (
        main(
            ["publish", "--run-id", "r-fail", "--domain", "macro"],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 1
    )
    assert wh.views == {}

    # Missed SLA (stale date 30 days ago vs 96h SLA): exits 0 without --strict, 1 with --strict.
    for spec in get_domain("macro").sla_datasets:
        assert spec.table_schema and spec.table_name and spec.column_name
        wh.max_vals[(spec.table_schema, spec.table_name, spec.column_name)] = date(2026, 11, 1)

    assert (
        main(
            ["sla", "--run-id", "r-fail", "--domain", "macro"],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 0
    )
    assert (
        main(
            ["sla", "--run-id", "r-fail", "--domain", "macro", "--strict"],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 1
    )

    assert (
        main(
            ["finish-run", "--run-id", "r-fail", "--status", "failed", "--error", "dbt test failed"],
            store=store,
            warehouse=wh,
            now=NOW + timedelta(seconds=10),
        )
        == 0
    )
    # Report on a failed run succeeds (exit 0) and writes failure files.
    assert (
        main(
            ["report", "--run-id", "r-fail", "--out", str(tmp_path / "rep")],
            store=store,
            warehouse=wh,
            now=NOW + timedelta(seconds=10),
        )
        == 0
    )
    assert (tmp_path / "rep" / "r-fail.md").is_file()

    # Unknown run-id on finish-run exits 1.
    assert (
        main(
            ["finish-run", "--run-id", "no-such-run", "--status", "failed"],
            store=store,
            warehouse=wh,
            now=NOW,
        )
        == 1
    )


def test_postgres_ops_store_executes_single_transaction_for_publications():
    executed: list[tuple[str, Any]] = []
    commits = 0

    class _FakeCursor:
        def execute(self, sql: str, params: Any = None) -> None:
            executed.append((sql.strip(), params))

        def fetchone(self) -> Any:
            return ("r1", "fdic", "manual", "success", NOW, NOW, None)

        def fetchall(self) -> list[Any]:
            return []

        def __enter__(self) -> _FakeCursor:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    class _FakeConn:
        def cursor(self) -> _FakeCursor:
            return _FakeCursor()

        def __enter__(self) -> _FakeConn:
            return self

        def __exit__(self, exc_type: Any, *_: Any) -> None:
            nonlocal commits
            if exc_type is None:
                commits += 1

    pg_store = PostgresOpsStore("postgresql://localhost/test", connect_fn=lambda _dsn: _FakeConn())
    pg_store.migrate()
    assert commits == 1

    pubs = [
        PublicationRecord("r1", "crypto", "marts.fct_crypto_trade", 11, 100, "publish", NOW),
        PublicationRecord("r1", "crypto", "ds.crypto_bars_1m", 12, 10, "publish", NOW),
    ]
    pg_store.record_publications(pubs)
    # Both publication upserts committed together in a single transaction context.
    assert commits == 2
    pub_inserts = [s for s, _ in executed if "INSERT INTO ops.publications" in s]
    assert len(pub_inserts) == 2


def test_start_run_waits_for_another_batch_domain_but_not_for_a_crashed_one():
    store = _InMemoryOpsStore()
    args = ["start-run", "--trigger", "manual", "--domain"]
    assert main([*args, "macro", "--run-id", "m1"], store=store, now=NOW) == 0
    assert main([*args, "fdic", "--run-id", "f1"], store=store, now=NOW) == 1
    assert "f1" not in store.runs
    assert main([*args, "macro", "--run-id", "m1"], store=store, now=NOW) == 0  # its own retry
    assert main([*args, "crypto", "--run-id", "c1"], store=store, now=NOW) == 0
    assert main([*args, "fdic", "--run-id", "f1"], store=store, now=NOW + timedelta(hours=13)) == 0


def test_record_late_creates_the_table_and_keeps_the_airflow_run_id() -> None:
    store = _InMemoryOpsStore()
    argv = ["record-late", "--run-id", "scheduled__2026-12-29T22:00:00+00:00", "--domain", "sec", "--limit-minutes", "120"]

    assert main(argv, store=store, now=NOW) == 0
    assert store.migrated
    assert store.late == {("sec", "scheduled__2026-12-29T22:00:00+00:00"): 120}


def test_deadline_callback_calls_the_cli_with_the_run_airflow_reports(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[list[str]] = []
    monkeypatch.setattr(late.subprocess, "run", lambda argv, **_: calls.append(argv))
    late.report_late_run("sec", 120, {"dag_run": {"dag_run_id": "manual__1", "dag_id": "ledgerflow_sec"}})

    assert calls[0][1:] == [
        "-m", "ledgerflow.ops", "record-late", "--run-id", "manual__1", "--domain", "sec", "--limit-minutes", "120",
    ]
