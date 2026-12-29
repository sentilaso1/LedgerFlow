"""Iceberg table compaction, safe view re-pinning, and snapshot expiration."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ledgerflow.ops.domains import (
    ALL_GOLD_TABLES,
    SCHEMA_STREAM,
    STREAM_TRADES_TABLE,
)
from ledgerflow.ops.store import OpsStore, PublicationRecord, utcnow
from ledgerflow.ops.warehouse import Warehouse


@dataclass(frozen=True)
class TableMaintenanceAction:
    table_name: str
    action: str
    reason: str
    previous_snapshot_id: int | None = None
    current_snapshot_id: int | None = None
    row_count: int | None = None
    repinned: bool = False
    expired: bool = False


def should_maintain_gold_table(
    pub: PublicationRecord | None,
    current_snapshot_id: int | None,
) -> tuple[bool, str]:
    """Allow compaction and expiration only when the published snapshot is the table's current one."""
    if pub is None:
        return False, "table has not been published yet"
    if current_snapshot_id is None:
        return (
            False,
            f"table has no current snapshot in warehouse (published={pub.snapshot_id})",
        )
    if pub.snapshot_id != current_snapshot_id:
        return (
            False,
            f"published snapshot {pub.snapshot_id} != current snapshot {current_snapshot_id}; "
            "expiring could delete a snapshot that users read",
        )
    return True, "published snapshot matches current snapshot"


def run_maintenance(
    store: OpsStore,
    warehouse: Warehouse,
    *,
    retention_days: int = 7,
    now: datetime | None = None,
) -> list[TableMaintenanceAction]:
    """Compact and expire snapshots on safe gold tables, plus optimize `stream.coinbase_trades`."""
    if isinstance(retention_days, bool) or not isinstance(retention_days, int) or retention_days < 1:
        raise ValueError(f"retention_days must be an integer >= 1, got {retention_days!r}")

    published_at = now or utcnow()
    current_pubs = store.get_current_publications()
    actions: list[TableMaintenanceAction] = []

    for gold in ALL_GOLD_TABLES:
        pub = current_pubs.get(gold.qualified_name)
        if pub is None:
            _, reason = should_maintain_gold_table(None, None)
            actions.append(
                TableMaintenanceAction(
                    table_name=gold.qualified_name,
                    action="skipped",
                    reason=reason,
                )
            )
            continue

        current_snap = warehouse.current_snapshot_id(gold.schema, gold.name)
        allowed, reason = should_maintain_gold_table(pub, current_snap)
        if not allowed:
            actions.append(
                TableMaintenanceAction(
                    table_name=gold.qualified_name,
                    action="skipped",
                    reason=reason,
                    previous_snapshot_id=pub.snapshot_id,
                    current_snapshot_id=current_snap,
                    row_count=pub.row_count,
                )
            )
            continue

        warehouse.optimize_table(gold.schema, gold.name)
        after_snap = warehouse.current_snapshot_id(gold.schema, gold.name)
        repinned = False
        final_snap = pub.snapshot_id

        if after_snap is not None and after_snap != pub.snapshot_id:
            new_count = warehouse.snapshot_row_count(gold.schema, gold.name, after_snap)
            if new_count != pub.row_count:
                raise RuntimeError(
                    f"{gold.qualified_name} row count changed during optimize "
                    f"({new_count} != {pub.row_count}); refusing to re-pin or expire"
                )
            warehouse.ensure_published_schema()
            warehouse.create_published_view(gold, after_snap)
            view_count = warehouse.published_view_row_count(gold)
            if view_count != pub.row_count:
                raise RuntimeError(
                    f"{gold.published_view} count ({view_count}) != {pub.row_count} after compaction"
                )
            store.record_publications(
                [
                    PublicationRecord(
                        run_id=f"compaction-{after_snap}",
                        domain=pub.domain,
                        table_name=gold.qualified_name,
                        snapshot_id=after_snap,
                        row_count=new_count,
                        reason="compaction",
                        published_at=published_at,
                    )
                ]
            )
            repinned = True
            final_snap = after_snap

        warehouse.expire_snapshots(gold.schema, gold.name, retention_days)
        actions.append(
            TableMaintenanceAction(
                table_name=gold.qualified_name,
                action="maintained",
                reason="compacted, re-pinned view, and expired snapshots"
                if repinned
                else "optimized (no new snapshot) and expired snapshots",
                previous_snapshot_id=pub.snapshot_id,
                current_snapshot_id=final_snap,
                row_count=pub.row_count,
                repinned=repinned,
                expired=True,
            )
        )

    stream_table = f"{SCHEMA_STREAM}.{STREAM_TRADES_TABLE}"
    if warehouse.table_exists(SCHEMA_STREAM, STREAM_TRADES_TABLE):
        warehouse.optimize_table(SCHEMA_STREAM, STREAM_TRADES_TABLE)
        actions.append(
            TableMaintenanceAction(
                table_name=stream_table,
                action="optimized",
                reason="optimized streaming sink table (no view)",
            )
        )
    else:
        actions.append(
            TableMaintenanceAction(
                table_name=stream_table,
                action="skipped",
                reason="streaming table does not exist",
            )
        )

    return actions
