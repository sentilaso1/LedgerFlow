"""Row-count reconciliation across source manifest, bronze, silver, quarantine, and streaming."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime

from ledgerflow.ops.domains import (
    SCHEMA_BRONZE,
    SCHEMA_QUARANTINE,
    SCHEMA_SILVER,
    STREAM_QUARANTINE_TABLE,
    STREAM_TRADES_TABLE,
    ReconcileDatasetSpec,
    get_domain,
)
from ledgerflow.ops.store import OpsStore, ReconciliationRecord, utcnow
from ledgerflow.ops.warehouse import Warehouse


def _join_notes(base: str | None, extra: str | None) -> str | None:
    parts = [p for p in (base, extra) if p]
    return "; ".join(parts) if parts else None


def evaluate_batch_dataset(
    run_id: str,
    spec: ReconcileDatasetSpec,
    *,
    source_rows: int | None,
    bronze_rows: int,
    accountable_rows: int,
    silver_rows: int,
    quarantine_rows: int,
    checked_at: datetime,
) -> ReconciliationRecord:
    """Evaluate reconciliation totals for one batch dataset without I/O."""
    processed = silver_rows + quarantine_rows
    if source_rows is None:
        diff = (processed - accountable_rows) if spec.check_processed else bronze_rows
        return ReconciliationRecord(
            run_id=run_id,
            dataset=spec.dataset,
            source_rows=None,
            bronze_rows=bronze_rows,
            accountable_rows=accountable_rows,
            silver_rows=silver_rows,
            quarantine_rows=quarantine_rows,
            difference=diff,
            status="failed",
            note=_join_notes(spec.default_note, "no ok manifest rows"),
            checked_at=checked_at,
        )

    bronze_diff = bronze_rows - source_rows
    if not spec.check_processed:
        ok = bronze_diff == 0
        mismatch = None if ok else f"source ({source_rows}) != bronze ({bronze_rows})"
        return ReconciliationRecord(
            run_id=run_id,
            dataset=spec.dataset,
            source_rows=source_rows,
            bronze_rows=bronze_rows,
            accountable_rows=accountable_rows,
            silver_rows=silver_rows,
            quarantine_rows=quarantine_rows,
            difference=bronze_diff,
            status="ok" if ok else "failed",
            note=_join_notes(spec.default_note, mismatch),
            checked_at=checked_at,
        )

    processed_diff = processed - accountable_rows
    problems: list[str] = []
    if bronze_diff != 0:
        problems.append(f"source ({source_rows}) != bronze ({bronze_rows})")
    if processed_diff != 0:
        problems.append(f"silver + quarantine ({processed}) != accountable ({accountable_rows})")
    diff = processed_diff if processed_diff != 0 else bronze_diff
    return ReconciliationRecord(
        run_id=run_id,
        dataset=spec.dataset,
        source_rows=source_rows,
        bronze_rows=bronze_rows,
        accountable_rows=accountable_rows,
        silver_rows=silver_rows,
        quarantine_rows=quarantine_rows,
        difference=diff,
        status="ok" if not problems else "failed",
        note=_join_notes(spec.default_note, "; ".join(problems) if problems else None),
        checked_at=checked_at,
    )


def evaluate_crypto_reconciliation(
    run_id: str,
    *,
    product_counts: Sequence[tuple[str, int, int]],
    batch_invalid_rows: int,
    quarantine_rows: int,
    checked_at: datetime,
) -> list[ReconciliationRecord]:
    """Evaluate per-product trade counts and invalid batch counts for `crypto`."""
    results: list[ReconciliationRecord] = []
    if not product_counts:
        results.append(
            ReconciliationRecord(
                run_id=run_id,
                dataset=STREAM_TRADES_TABLE,
                source_rows=0,
                bronze_rows=0,
                accountable_rows=0,
                silver_rows=0,
                quarantine_rows=0,
                difference=0,
                status="failed",
                note="no trades in stream.coinbase_trades or marts.fct_crypto_trade",
                checked_at=checked_at,
            )
        )
    else:
        for product_id, sink_rows, mart_rows in sorted(product_counts, key=lambda x: x[0]):
            diff = mart_rows - sink_rows
            ok = diff == 0
            note = (
                "stream.coinbase_trades vs marts.fct_crypto_trade"
                if ok
                else f"fct_crypto_trade ({mart_rows}) != stream.coinbase_trades ({sink_rows})"
            )
            results.append(
                ReconciliationRecord(
                    run_id=run_id,
                    dataset=f"{STREAM_TRADES_TABLE}:{product_id}",
                    source_rows=sink_rows,
                    bronze_rows=sink_rows,
                    accountable_rows=sink_rows,
                    silver_rows=mart_rows,
                    quarantine_rows=0,
                    difference=diff,
                    status="ok" if ok else "failed",
                    note=note,
                    checked_at=checked_at,
                )
            )

    q_diff = quarantine_rows - batch_invalid_rows
    q_ok = q_diff == 0
    q_note = (
        "stream.sink_batches.rows_invalid vs stream.coinbase_trades_quarantine"
        if q_ok
        else f"quarantine ({quarantine_rows}) != sink_batches.rows_invalid ({batch_invalid_rows})"
    )
    results.append(
        ReconciliationRecord(
            run_id=run_id,
            dataset=STREAM_QUARANTINE_TABLE,
            source_rows=batch_invalid_rows,
            bronze_rows=batch_invalid_rows,
            accountable_rows=batch_invalid_rows,
            silver_rows=0,
            quarantine_rows=quarantine_rows,
            difference=q_diff,
            status="ok" if q_ok else "failed",
            note=q_note,
            checked_at=checked_at,
        )
    )
    return results


def reconcile_domain(
    run_id: str,
    domain_name: str,
    store: OpsStore,
    warehouse: Warehouse,
    *,
    now: datetime | None = None,
) -> list[ReconciliationRecord]:
    """Query Trino, evaluate reconciliation for `domain_name`, and persist results."""
    domain = get_domain(domain_name)
    checked_at = now or utcnow()

    if domain.is_streaming:
        product_counts = warehouse.crypto_product_counts()
        invalid_rows, quarantine_rows = warehouse.crypto_invalid_counts()
        records = evaluate_crypto_reconciliation(
            run_id,
            product_counts=product_counts,
            batch_invalid_rows=invalid_rows,
            quarantine_rows=quarantine_rows,
            checked_at=checked_at,
        )
    else:
        manifest_stats = warehouse.manifest_dataset_stats(
            [spec.dataset for spec in domain.reconcile_datasets]
        )
        records = []
        for spec in domain.reconcile_datasets:
            m_stat = manifest_stats.get(spec.dataset)
            source_rows = m_stat.expected_rows if (m_stat and m_stat.partitions > 0) else None
            bronze_rows = warehouse.table_count(SCHEMA_BRONZE, spec.bronze_table)
            if (
                spec.accountable_schema == SCHEMA_BRONZE
                and spec.effective_accountable_table == spec.bronze_table
            ):
                accountable_rows = bronze_rows
            else:
                accountable_rows = warehouse.table_count(
                    spec.accountable_schema, spec.effective_accountable_table
                )
            silver_rows = warehouse.table_count(SCHEMA_SILVER, spec.silver_table)
            quarantine_rows = warehouse.table_count(SCHEMA_QUARANTINE, spec.quarantine_table)
            records.append(
                evaluate_batch_dataset(
                    run_id,
                    spec,
                    source_rows=source_rows,
                    bronze_rows=bronze_rows,
                    accountable_rows=accountable_rows,
                    silver_rows=silver_rows,
                    quarantine_rows=quarantine_rows,
                    checked_at=checked_at,
                )
            )

    store.upsert_reconciliation_results(records)
    return records
