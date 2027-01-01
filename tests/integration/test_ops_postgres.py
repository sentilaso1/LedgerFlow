"""Integration tests for `PostgresOpsStore` and ops lifecycle against real `postgres:16`."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from ledgerflow.metrics.collect import PostgresOpsMetricsSource
from ledgerflow.ops.__main__ import main as ops_main
from ledgerflow.ops.domains import GoldTable, get_domain
from ledgerflow.ops.publish import publish_domain
from ledgerflow.ops.store import (
    DqRecord,
    PostgresOpsStore,
    PublicationRecord,
    ReconciliationRecord,
    SlaRecord,
)

pytestmark = pytest.mark.integration

T0 = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)


class _StubPublishWarehouse:
    """In-memory warehouse stub paired with real `postgres:16` to test publish and rollback."""

    def __init__(
        self,
        snapshots: dict[tuple[str, str], int],
        counts: dict[tuple[str, str, int], int],
        *,
        bad_view_table: str | None = None,
    ) -> None:
        self.snapshots = dict(snapshots)
        self.counts = dict(counts)
        self.bad_view_table = bad_view_table
        self.views: dict[str, int] = {}

    def current_snapshot_id(self, schema: str, table: str) -> int | None:
        return self.snapshots.get((schema, table))

    def snapshot_row_count(self, schema: str, table: str, snapshot_id: int) -> int:
        return self.counts[(schema, table, snapshot_id)]

    def ensure_published_schema(self) -> None:
        return None

    def create_published_view(self, gold: GoldTable, snapshot_id: int) -> None:
        self.views[gold.qualified_name] = snapshot_id

    def published_view_row_count(self, gold: GoldTable) -> int:
        if gold.name == self.bad_view_table:
            return -1
        snap = self.views[gold.qualified_name]
        return self.counts[(gold.schema, gold.name, snap)]


def _wait_for_postgres(dsn: str, psycopg_mod: Any, timeout_s: float = 30.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with psycopg_mod.connect(dsn) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1")
            return
        except Exception as exc:
            last_err = exc
            time.sleep(0.3)
    raise RuntimeError(f"postgres:16 did not accept connections within {timeout_s}s: {last_err}")


@pytest.fixture(scope="module")
def postgres_dsn() -> Iterator[str]:
    pytest.importorskip("testcontainers")
    psycopg = pytest.importorskip("psycopg")
    from testcontainers.postgres import PostgresContainer

    container = PostgresContainer("postgres:16")
    try:
        container.start()
    except Exception as exc:
        with contextlib.suppress(Exception):
            container.stop()
        pytest.skip(f"Docker unavailable for postgres:16 testcontainer: {exc}")

    try:
        host = container.get_container_host_ip()
        port = container.get_exposed_port(5432)
        dsn = (
            f"postgresql://{container.username}:{container.password}"
            f"@{host}:{port}/{container.dbname}"
        )
        _wait_for_postgres(dsn, psycopg)
        yield dsn
    finally:
        with contextlib.suppress(Exception):
            container.stop()


@pytest.fixture()
def ops_store(postgres_dsn: str) -> PostgresOpsStore:
    import psycopg

    store = PostgresOpsStore(postgres_dsn)
    store.migrate()
    with psycopg.connect(postgres_dsn) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "TRUNCATE ops.pipeline_runs, ops.reconciliation_results, "
                "ops.dq_results, ops.sla_results, ops.publications, ops.late_runs RESTART IDENTITY"
            )
    return store


def test_ops_migrations_idempotent_and_run_lifecycle(
    ops_store: PostgresOpsStore,
    postgres_dsn: str,
) -> None:
    import psycopg

    # Re-running migrate() against an existing schema must be a clean no-op.
    ops_store.migrate()

    started = ops_store.start_run("fdic-r1", "fdic", "scheduled", T0)
    assert started.status == "running"
    assert started.finished_at is None

    loaded = ops_store.get_run("fdic-r1")
    assert loaded == started

    ops_store.upsert_dq_results(
        [
            DqRecord("fdic-r1", "model.ledgerflow.fct_bank_quarter", "model", "success", None, 2.5, None),
            DqRecord("fdic-r1", "test.ledgerflow.warn_mergers", "test", "warn", 2, 0.4, "2 warnings"),
        ]
    )
    ops_store.upsert_reconciliation_results(
        [
            ReconciliationRecord(
                "fdic-r1", "financials", 1000, 1000, 1000, 999, 1, 0, "ok", None, T0
            ),
        ]
    )
    ops_store.upsert_sla_results(
        [
            SlaRecord(
                "fdic-r1",
                "fdic_financials",
                "last_successful_load",
                T0 - timedelta(hours=4),
                Decimal("4.0000"),
                Decimal("2400"),
                True,
                T0,
            ),
        ]
    )

    finished_at = T0 + timedelta(seconds=45)
    finished = ops_store.finish_run("fdic-r1", "success", finished_at)
    assert finished.status == "success"
    assert finished.finished_at == finished_at
    assert ops_store.last_successful_run_at("fdic") == finished_at
    assert ops_store.latest_finished_status("fdic") == "success"

    # Metrics source reads the real Postgres schema accurately.
    snap = PostgresOpsMetricsSource(ops_store).read_snapshot(now=T0 + timedelta(seconds=105))
    assert len(snap.runs) == 1
    assert snap.runs[0].domain == "fdic"
    assert snap.runs[0].status == "success"
    assert snap.runs[0].duration_seconds == pytest.approx(45.0)
    assert snap.dbt_runs[0].failures == 0
    assert snap.dbt_runs[0].warnings == 1
    assert snap.reconciliations[0].difference == 0
    assert snap.reconciliations[0].ok is True
    assert snap.slas[0].age_hours == pytest.approx(4.0)
    assert snap.slas[0].met is True

    # Postgres CHECK constraint rejects invalid status strings at the database level.
    with psycopg.connect(postgres_dsn) as conn:
        with conn.cursor() as cur:
            with pytest.raises(psycopg.Error):
                cur.execute(
                    "INSERT INTO ops.pipeline_runs (run_id, domain, trigger, status, started_at) "
                    "VALUES ('bad', 'fdic', 'manual', 'unknown', %s)",
                    (T0,),
                )


def test_only_one_running_batch_domain_at_a_time(ops_store: PostgresOpsStore) -> None:
    # First batch domain starts and holds the batch slot.
    assert (
        ops_main(
            ["start-run", "--run-id", "macro-1", "--domain", "macro", "--trigger", "scheduled"],
            store=ops_store,
            now=T0,
        )
        == 0
    )

    # A second batch domain is refused while macro-1 is running.
    assert (
        ops_main(
            ["start-run", "--run-id", "fdic-1", "--domain", "fdic", "--trigger", "scheduled"],
            store=ops_store,
            now=T0 + timedelta(minutes=1),
        )
        == 1
    )
    assert ops_store.get_run("fdic-1") is None

    # Retrying the same run_id is allowed, and streaming domain `crypto` does not block on batch.
    assert (
        ops_main(
            ["start-run", "--run-id", "macro-1", "--domain", "macro", "--trigger", "scheduled"],
            store=ops_store,
            now=T0 + timedelta(minutes=2),
        )
        == 0
    )
    assert (
        ops_main(
            ["start-run", "--run-id", "crypto-1", "--domain", "crypto", "--trigger", "scheduled"],
            store=ops_store,
            now=T0 + timedelta(minutes=2),
        )
        == 0
    )

    # Once macro-1 finishes, fdic-1 acquires the slot.
    ops_store.finish_run("macro-1", "success", T0 + timedelta(minutes=5))
    assert (
        ops_main(
            ["start-run", "--run-id", "fdic-1", "--domain", "fdic", "--trigger", "scheduled"],
            store=ops_store,
            now=T0 + timedelta(minutes=6),
        )
        == 0
    )

    # A crashed batch run older than STALE_RUN (12h) no longer blocks another batch domain.
    assert (
        ops_main(
            ["start-run", "--run-id", "sec-1", "--domain", "sec", "--trigger", "scheduled"],
            store=ops_store,
            now=T0 + timedelta(hours=13),
        )
        == 0
    )


def test_current_publications_after_publish_and_rollback(ops_store: PostgresOpsStore) -> None:
    golds = get_domain("crypto").gold_tables

    def seed_passing_run(run_id: str, at: datetime) -> None:
        ops_store.start_run(run_id, "crypto", "manual", at)
        ops_store.upsert_dq_results(
            [DqRecord(run_id, "model.ledgerflow.fct_crypto_trade", "model", "success", None, 1.0, None)]
        )
        ops_store.upsert_reconciliation_results(
            [
                ReconciliationRecord(
                    run_id, "coinbase_trades:BTC-USD", 500, 500, 500, 500, 0, 0, "ok", None, at
                )
            ]
        )

    # Release 1: snapshots 1001..1003.
    seed_passing_run("crypto-r1", T0)
    snaps_v1 = {(g.schema, g.name): 1000 + i for i, g in enumerate(golds, start=1)}
    counts_v1 = {(g.schema, g.name, 1000 + i): 100 * i for i, g in enumerate(golds, start=1)}
    wh_v1 = _StubPublishWarehouse(snaps_v1, counts_v1)

    out1 = publish_domain(
        "crypto-r1", "crypto", ops_store, wh_v1, now=T0 + timedelta(minutes=1)  # type: ignore[arg-type]
    )
    assert out1.allowed is True
    cur1 = ops_store.get_current_publications()
    assert {k: v.snapshot_id for k, v in cur1.items()} == {
        g.qualified_name: 1000 + i for i, g in enumerate(golds, start=1)
    }

    # Release 2: snapshots 2001..2003 supersede Release 1 in `ops.current_publications`.
    t_r2 = T0 + timedelta(minutes=10)
    seed_passing_run("crypto-r2", t_r2)
    snaps_v2 = {(g.schema, g.name): 2000 + i for i, g in enumerate(golds, start=1)}
    counts_v2 = {
        **counts_v1,
        **{(g.schema, g.name, 2000 + i): 200 * i for i, g in enumerate(golds, start=1)},
    }
    wh_v2 = _StubPublishWarehouse(snaps_v2, counts_v2)

    out2 = publish_domain(
        "crypto-r2", "crypto", ops_store, wh_v2, now=t_r2 + timedelta(minutes=1)  # type: ignore[arg-type]
    )
    assert out2.allowed is True
    cur2 = ops_store.get_current_publications()
    assert {k: v.snapshot_id for k, v in cur2.items()} == {
        g.qualified_name: 2000 + i for i, g in enumerate(golds, start=1)
    }
    assert len(ops_store.get_run_publications("crypto-r1")) == len(golds)

    # Release 3 fails mid-publish on the second view: views roll back to v2 and DB stays at v2.
    t_r3 = T0 + timedelta(minutes=20)
    seed_passing_run("crypto-r3", t_r3)
    snaps_v3 = {(g.schema, g.name): 3000 + i for i, g in enumerate(golds, start=1)}
    counts_v3 = {
        **counts_v2,
        **{(g.schema, g.name, 3000 + i): 300 * i for i, g in enumerate(golds, start=1)},
    }
    wh_v3 = _StubPublishWarehouse(snaps_v3, counts_v3, bad_view_table=golds[1].name)

    with pytest.raises(RuntimeError, match="count"):
        publish_domain(
            "crypto-r3", "crypto", ops_store, wh_v3, now=t_r3 + timedelta(minutes=1)  # type: ignore[arg-type]
        )

    assert wh_v3.views[golds[0].qualified_name] == 2001
    assert wh_v3.views[golds[1].qualified_name] == 2002
    cur_after_fail = ops_store.get_current_publications()
    assert {k: v.snapshot_id for k, v in cur_after_fail.items()} == {
        g.qualified_name: 2000 + i for i, g in enumerate(golds, start=1)
    }

    # Explicit rollback to Release 1 updates `ops.current_publications` back to 1001..1003.
    rollback_at = T0 + timedelta(minutes=30)
    ops_store.record_publications(
        [
            PublicationRecord(
                run_id="rollback-to-r1",
                domain="crypto",
                table_name=g.qualified_name,
                snapshot_id=1000 + i,
                row_count=100 * i,
                reason="rollback",
                published_at=rollback_at,
            )
            for i, g in enumerate(golds, start=1)
        ]
    )
    cur_rolled_back = ops_store.get_current_publications()
    assert {k: (v.snapshot_id, v.reason) for k, v in cur_rolled_back.items()} == {
        g.qualified_name: (1000 + i, "rollback") for i, g in enumerate(golds, start=1)
    }


def test_late_run_shows_until_a_run_of_the_same_domain_finishes(ops_store: PostgresOpsStore) -> None:
    source = PostgresOpsMetricsSource(ops_store)

    def late_domains(at: datetime) -> set[str]:
        return {run.domain for run in source.read_snapshot(now=at).runs if run.late}

    ops_store.start_run("sec-r1", "sec", "scheduled", T0)
    ops_store.start_run("macro-r1", "macro", "scheduled", T0)
    assert late_domains(T0) == set()

    missed_at = T0 + timedelta(minutes=120)
    ops_store.record_late_run("sec", "scheduled__1", 120, missed_at)
    ops_store.record_late_run("sec", "scheduled__1", 120, missed_at + timedelta(hours=9))  # repeated call
    ops_store.finish_run("macro-r1", "success", missed_at + timedelta(minutes=1))
    assert late_domains(missed_at) == {"sec"}

    ops_store.finish_run("sec-r1", "failed", missed_at + timedelta(minutes=5), error="dbt_build")
    assert late_domains(missed_at + timedelta(minutes=5)) == set()
