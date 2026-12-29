"""Failure drill: temporarily delete one backed-up silver row and verify reconciliation + publish gate."""

from __future__ import annotations

import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol, TextIO

from ledgerflow.metrics.collect import (
    LedgerFlowMetricsCollector,
    OpsMetricsSnapshot,
    PostgresOpsMetricsSource,
    ReconciliationMetric,
    render_metrics_text,
)
from ledgerflow.ops.domains import CATALOG, SCHEMA_SILVER, check_ident
from ledgerflow.ops.publish import publish_domain
from ledgerflow.ops.reconcile import reconcile_domain
from ledgerflow.ops.store import OpsStore, PostgresOpsStore, utcnow
from ledgerflow.ops.warehouse import TrinoWarehouse, Warehouse

try:
    from scripts.drills import common
except ModuleNotFoundError:  # pragma: no cover - direct script invocation fallback
    import common  # type: ignore[no-redef]

TARGET_DOMAIN = "fdic"
TARGET_DATASET = "failures"
TARGET_TABLE = "fdic_failures"
BACKUP_TABLE = "drill_backup_fdic_failures"

SPEC = common.DrillSpec(
    name="missing_row",
    what_it_breaks=(
        "Copies one row from iceberg.silver.fdic_failures into a temporary backup table, "
        "then deletes that single row from iceberg.silver.fdic_failures."
    ),
    expected_detection=(
        "reconcile_domain('fdic') reports status='failed' and difference=-1 on dataset 'failures', "
        "publish_domain('fdic') refuses to advance published views, and exporter metric "
        "ledgerflow_reconciliation_difference_rows{dataset='failures',domain='fdic'} equals -1."
    ),
    restoration=(
        "Re-inserts the backed-up row into iceberg.silver.fdic_failures, drops the backup table, "
        "and re-runs reconciliation back to difference=0."
    ),
)


class MissingRowWarehouse(Warehouse, Protocol):
    """Warehouse protocol extended with single-row backup, delete, and restore operations."""

    def pick_target_row_id(self) -> str: ...

    def backup_single_row(self, row_id: str) -> int: ...

    def delete_single_row(self, row_id: str) -> None: ...

    def restore_from_backup(self, row_id: str) -> None: ...

    def drop_backup_table(self) -> None: ...


class TrinoMissingRowAdapter:
    """Adapts `TrinoWarehouse` with SQL helpers for backing up and restoring one `fdic_failures` row."""

    def __init__(self, warehouse: TrinoWarehouse) -> None:
        self._wh = warehouse
        check_ident(TARGET_TABLE)
        check_ident(BACKUP_TABLE)
        self._fq_target = f"{CATALOG}.{SCHEMA_SILVER}.{TARGET_TABLE}"
        self._fq_backup = f"{CATALOG}.{SCHEMA_SILVER}.{BACKUP_TABLE}"

    def __getattr__(self, name: str) -> Any:
        return getattr(self._wh, name)

    @staticmethod
    def _quote_literal(row_id: str) -> str:
        if not row_id or any(ch in row_id for ch in ("\x00", "\r", "\n")):
            raise ValueError(f"unsafe row id literal: {row_id!r}")
        escaped = row_id.replace("'", "''")
        return f"'{escaped}'"

    def pick_target_row_id(self) -> str:
        row = self._wh._query_one(f"SELECT id FROM {self._fq_target} ORDER BY id LIMIT 1")
        if row is None or row[0] is None:
            raise RuntimeError(f"{self._fq_target} has no rows to run missing_row drill")
        return str(row[0])

    def backup_single_row(self, row_id: str) -> int:
        lit = self._quote_literal(row_id)
        self._wh._execute(f"DROP TABLE IF EXISTS {self._fq_backup}")
        self._wh._execute(
            f"CREATE TABLE {self._fq_backup} AS SELECT * FROM {self._fq_target} WHERE id = {lit}"
        )
        return self._wh.table_count(SCHEMA_SILVER, BACKUP_TABLE)

    def delete_single_row(self, row_id: str) -> None:
        lit = self._quote_literal(row_id)
        self._wh._execute(f"DELETE FROM {self._fq_target} WHERE id = {lit}")

    def restore_from_backup(self, row_id: str) -> None:
        if not self._wh.table_exists(SCHEMA_SILVER, BACKUP_TABLE):
            return
        lit = self._quote_literal(row_id)
        existing = self._wh._query_one(
            f"SELECT count(*) FROM {self._fq_target} WHERE id = {lit}"
        )
        present = int(existing[0]) if existing and existing[0] is not None else 0
        if present == 0:
            self._wh._execute(
                f"INSERT INTO {self._fq_target} SELECT * FROM {self._fq_backup} WHERE id = {lit}"
            )

    def drop_backup_table(self) -> None:
        self._wh._execute(f"DROP TABLE IF EXISTS {self._fq_backup}")


class _StaticOpsSource:
    def __init__(self, records: list[ReconciliationMetric]) -> None:
        self._snap = OpsMetricsSnapshot(reconciliations=tuple(records))

    def read_snapshot(self, *, now: datetime) -> OpsMetricsSnapshot:
        del now
        return self._snap


@dataclass
class _MissingRowState:
    drill_id: str
    target_row_id: str
    silver_rows: int
    recon_status: str
    recon_diff: int
    publication_snapshots: dict[str, int]
    backup_exists: bool
    broke_row: bool = False


def run_missing_row_drill(
    *,
    yes: bool,
    store: OpsStore,
    warehouse: MissingRowWarehouse,
    now_fn: Callable[[], datetime] = utcnow,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    drill_id = f"drill-missing-row-{uuid.uuid4().hex[:8]}"

    def _check_recon(run_id: str) -> tuple[str, int]:
        ts = now_fn()
        store.start_run(run_id, TARGET_DOMAIN, "drill", ts)
        records = reconcile_domain(run_id, TARGET_DOMAIN, store, warehouse, now=ts)
        by_ds = {r.dataset: r for r in records}
        rec = by_ds[TARGET_DATASET]
        terminal = "success" if all(r.status == "ok" for r in records) else "failed"
        store.finish_run(run_id, terminal, now_fn(), error=None if terminal == "success" else rec.note)
        return rec.status, rec.difference

    def record_before() -> _MissingRowState:
        store.migrate()
        common.expect(
            warehouse.table_exists(SCHEMA_SILVER, TARGET_TABLE),
            f"{SCHEMA_SILVER}.{TARGET_TABLE} does not exist",
        )
        silver_count = warehouse.table_count(SCHEMA_SILVER, TARGET_TABLE)
        common.expect(silver_count > 0, f"{SCHEMA_SILVER}.{TARGET_TABLE} is empty")
        row_id = warehouse.pick_target_row_id()
        status, diff = _check_recon(f"{drill_id}-before")
        common.expect(
            status == "ok" and diff == 0,
            f"baseline reconciliation for {TARGET_DATASET} is already failing "
            f"(status={status!r}, diff={diff}); refusing to inject fault",
        )
        pubs = {k: v.snapshot_id for k, v in store.get_current_publications().items()}
        return _MissingRowState(
            drill_id=drill_id,
            target_row_id=row_id,
            silver_rows=silver_count,
            recon_status=status,
            recon_diff=diff,
            publication_snapshots=pubs,
            backup_exists=warehouse.table_exists(SCHEMA_SILVER, BACKUP_TABLE),
        )

    def inject_and_detect(before: _MissingRowState) -> list[str]:
        backed_up = warehouse.backup_single_row(before.target_row_id)
        common.expect(
            backed_up == 1,
            f"expected 1 row in backup table before deleting, got {backed_up}",
        )
        warehouse.delete_single_row(before.target_row_id)
        before.broke_row = True

        broken_run = f"{before.drill_id}-broken"
        ts = now_fn()
        store.start_run(broken_run, TARGET_DOMAIN, "drill", ts)
        records = reconcile_domain(broken_run, TARGET_DOMAIN, store, warehouse, now=ts)
        by_ds = {r.dataset: r for r in records}
        rec = by_ds[TARGET_DATASET]
        common.expect(
            rec.status == "failed" and rec.difference == -1,
            f"expected failures reconciliation failed with diff=-1, got status={rec.status!r} "
            f"diff={rec.difference}",
        )

        gate = publish_domain(broken_run, TARGET_DOMAIN, store, warehouse, now=ts)
        store.finish_run(broken_run, "failed", now_fn(), error=gate.reason)
        common.expect(not gate.allowed, "publish gate unexpectedly allowed publishing a missing-row run")
        pubs_now = {k: v.snapshot_id for k, v in store.get_current_publications().items()}
        common.expect(
            pubs_now == before.publication_snapshots,
            "published snapshots changed despite reconciliation mismatch",
        )

        if isinstance(store, PostgresOpsStore):
            ops_source: Any = PostgresOpsMetricsSource(store)
        else:
            ops_source = _StaticOpsSource(
                [
                    ReconciliationMetric(
                        domain=TARGET_DOMAIN,
                        dataset=r.dataset,
                        difference=r.difference,
                        ok=(r.status == "ok"),
                    )
                    for r in records
                ]
            )
        collector = LedgerFlowMetricsCollector(
            ops_source=ops_source,
            cache_ttl_seconds=0.0,
            now_fn=now_fn,
        )
        samples = common.parse_prometheus_samples(render_metrics_text(collector).decode("utf-8"))
        labels = {"dataset": TARGET_DATASET, "domain": TARGET_DOMAIN}
        metric_diff = common.lookup_sample(samples, "ledgerflow_reconciliation_difference_rows", labels)
        metric_ok = common.lookup_sample(samples, "ledgerflow_reconciliation_ok", labels)
        common.expect(
            metric_diff == -1.0 and metric_ok == 0.0,
            f"exporter metrics did not report diff=-1/ok=0 (got diff={metric_diff}, ok={metric_ok})",
        )

        return [
            f"reconcile_domain flagged {TARGET_DATASET} status=failed difference={rec.difference}",
            f"publish_domain refused ({gate.reason})",
            "exporter reported ledgerflow_reconciliation_difference_rows=-1.0 and ok=0.0",
        ]

    def restore(before: _MissingRowState) -> None:
        try:
            if before.broke_row or warehouse.table_exists(SCHEMA_SILVER, BACKUP_TABLE):
                warehouse.restore_from_backup(before.target_row_id)
        finally:
            warehouse.drop_backup_table()

    def record_after(before: _MissingRowState) -> _MissingRowState:
        after_rows = warehouse.table_count(SCHEMA_SILVER, TARGET_TABLE)
        status, diff = _check_recon(f"{before.drill_id}-restored")
        pubs = {k: v.snapshot_id for k, v in store.get_current_publications().items()}
        return _MissingRowState(
            drill_id=before.drill_id,
            target_row_id=before.target_row_id,
            silver_rows=after_rows,
            recon_status=status,
            recon_diff=diff,
            publication_snapshots=pubs,
            backup_exists=warehouse.table_exists(SCHEMA_SILVER, BACKUP_TABLE),
        )

    def verify_restored(before: _MissingRowState, after: _MissingRowState) -> None:
        common.expect(
            after.silver_rows == before.silver_rows,
            f"restored silver row count {after.silver_rows} != original {before.silver_rows}",
        )
        common.expect(
            after.recon_status == "ok" and after.recon_diff == 0,
            f"restored reconciliation not ok (status={after.recon_status!r}, diff={after.recon_diff})",
        )
        common.expect(not after.backup_exists, "backup table still exists after cleanup")
        common.expect(
            after.publication_snapshots == before.publication_snapshots,
            "published snapshot ids changed across drill",
        )

    def build_rows(before: _MissingRowState, after: _MissingRowState) -> list[common.TableRow]:
        return [
            common.TableRow("silver.fdic_failures rows", str(before.silver_rows), str(after.silver_rows)),
            common.TableRow("failures recon status", before.recon_status, after.recon_status),
            common.TableRow("failures recon difference", str(before.recon_diff), str(after.recon_diff)),
            common.TableRow("backup table present", str(before.backup_exists), str(after.backup_exists)),
            common.TableRow(
                "published views tracked",
                str(len(before.publication_snapshots)),
                str(len(after.publication_snapshots)),
            ),
        ]

    return common.execute_drill(
        SPEC,
        yes=yes,
        record_before=record_before,
        inject_and_detect=inject_and_detect,
        restore=restore,
        record_after=record_after,
        verify_restored=verify_restored,
        build_rows=build_rows,
        out=out,
        err=err,
    )


def main(argv: list[str] | None = None) -> int:
    parser = common.build_drill_arg_parser(SPEC)
    args = parser.parse_args(argv)
    if not args.yes:
        return run_missing_row_drill(
            yes=False,
            store=None,  # type: ignore[arg-type]
            warehouse=None,  # type: ignore[arg-type]
        )
    env_file: Path = args.env_file
    store = PostgresOpsStore.from_env(env_file)
    warehouse = TrinoMissingRowAdapter(TrinoWarehouse.from_env(env_file))
    return run_missing_row_drill(yes=True, store=store, warehouse=warehouse)


if __name__ == "__main__":
    sys.exit(main())
