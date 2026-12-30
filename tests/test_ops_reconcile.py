from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone

from ledgerflow.ops.domains import YIELD_CURVE_RECON_NOTE, get_domain
from ledgerflow.ops.reconcile import (
    evaluate_batch_dataset,
    evaluate_crypto_reconciliation,
    reconcile_domain,
)
from ledgerflow.ops.store import ReconciliationRecord
from ledgerflow.ops.warehouse import ManifestDatasetStat

NOW = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)


class _FakeReconStore:
    def __init__(self) -> None:
        self.rows: dict[tuple[str, str], ReconciliationRecord] = {}

    def upsert_reconciliation_results(self, records: Sequence[ReconciliationRecord]) -> None:
        for rec in records:
            self.rows[(rec.run_id, rec.dataset)] = rec

    def for_run(self, run_id: str) -> list[ReconciliationRecord]:
        return [v for (rid, _), v in sorted(self.rows.items()) if rid == run_id]


class _FakeReconWarehouse:
    def __init__(self) -> None:
        self.manifests: dict[str, ManifestDatasetStat] = {}
        self.counts: dict[tuple[str, str], int] = {}
        self.crypto_products: list[tuple[str, int, int]] = []
        self.crypto_invalid: tuple[int, int] = (0, 0)

    def manifest_dataset_stats(self, datasets: Sequence[str]) -> dict[str, ManifestDatasetStat]:
        return {d: self.manifests[d] for d in datasets if d in self.manifests}

    def table_count(self, schema: str, table: str) -> int:
        return self.counts.get((schema, table), 0)

    def crypto_product_counts(self) -> list[tuple[str, int, int]]:
        return list(self.crypto_products)

    def crypto_invalid_counts(self) -> tuple[int, int]:
        return self.crypto_invalid


def test_standard_batch_reconciliation_ok_and_failures():
    spec = get_domain("fdic").reconcile_datasets[0]  # financials

    ok = evaluate_batch_dataset(
        "r1",
        spec,
        source_rows=1000,
        bronze_rows=1000,
        accountable_rows=1000,
        silver_rows=999,
        quarantine_rows=1,
        checked_at=NOW,
    )
    assert ok.status == "ok"
    assert ok.difference == 0

    bronze_mismatch = evaluate_batch_dataset(
        "r1",
        spec,
        source_rows=1000,
        bronze_rows=995,
        accountable_rows=995,
        silver_rows=994,
        quarantine_rows=1,
        checked_at=NOW,
    )
    assert bronze_mismatch.status == "failed"
    assert bronze_mismatch.difference == -5
    assert "source (1000) != bronze (995)" in (bronze_mismatch.note or "")

    silver_mismatch = evaluate_batch_dataset(
        "r1",
        spec,
        source_rows=1000,
        bronze_rows=1000,
        accountable_rows=1000,
        silver_rows=990,
        quarantine_rows=5,
        checked_at=NOW,
    )
    assert silver_mismatch.status == "failed"
    assert silver_mismatch.difference == -5

    no_manifest = evaluate_batch_dataset(
        "r1",
        spec,
        source_rows=None,
        bronze_rows=0,
        accountable_rows=0,
        silver_rows=0,
        quarantine_rows=0,
        checked_at=NOW,
    )
    assert no_manifest.status == "failed"
    assert "no ok manifest rows" in (no_manifest.note or "")


def test_yield_curve_special_rule_checks_only_source_equals_bronze():
    macro_specs = {s.dataset: s for s in get_domain("macro").reconcile_datasets}
    yc = macro_specs["yield_curve"]

    # Bronze is wide (250 days), silver is long (3,200 tenor points): still ok when source == bronze.
    ok = evaluate_batch_dataset(
        "r-yc",
        yc,
        source_rows=250,
        bronze_rows=250,
        accountable_rows=250,
        silver_rows=3200,
        quarantine_rows=0,
        checked_at=NOW,
    )
    assert ok.status == "ok"
    assert ok.difference == 0
    assert ok.note == YIELD_CURVE_RECON_NOTE
    assert "assert_macro_row_count_reconciliation" in (ok.note or "")

    bad = evaluate_batch_dataset(
        "r-yc",
        yc,
        source_rows=250,
        bronze_rows=248,
        accountable_rows=248,
        silver_rows=3200,
        quarantine_rows=0,
        checked_at=NOW,
    )
    assert bad.status == "failed"
    assert bad.difference == -2
    assert "assert_macro_row_count_reconciliation" in (bad.note or "")
    assert "source (250) != bronze (248)" in (bad.note or "")


def test_companyfacts_special_rule_reconciles_against_curated_staging():
    store = _FakeReconStore()
    wh = _FakeReconWarehouse()

    wh.manifests["submissions"] = ManifestDatasetStat("submissions", 1, 500, NOW)
    wh.counts[("bronze", "sec_submissions")] = 500
    wh.counts[("silver", "sec_submissions")] = 498
    wh.counts[("quarantine", "sec_submissions")] = 2

    wh.manifests["nonreliance"] = ManifestDatasetStat("nonreliance", 1, 40, NOW)
    wh.counts[("bronze", "sec_nonreliance")] = 40
    wh.counts[("silver", "sec_nonreliance")] = 39
    wh.counts[("quarantine", "sec_nonreliance")] = 1

    # Bronze holds 10,000 raw XBRL facts, but only 2,000 belong to curated concepts.
    wh.manifests["companyfacts"] = ManifestDatasetStat("companyfacts", 100, 10_000, NOW)
    wh.counts[("bronze", "sec_companyfacts")] = 10_000
    wh.counts[("staging", "stg_sec__facts_curated")] = 2_000
    wh.counts[("silver", "sec_facts")] = 1_995
    wh.counts[("quarantine", "sec_facts")] = 5

    rows = reconcile_domain("r-sec", "sec", store, wh, now=NOW)  # type: ignore[arg-type]
    by_ds = {r.dataset: r for r in rows}

    cf = by_ds["companyfacts"]
    assert cf.status == "ok"
    assert cf.source_rows == 10_000
    assert cf.bronze_rows == 10_000
    assert cf.accountable_rows == 2_000
    assert cf.silver_rows == 1_995
    assert cf.quarantine_rows == 5
    assert cf.difference == 0
    assert "stg_sec__facts_curated" in (cf.note or "")

    # Retry on same run_id is idempotent (no duplicate rows).
    reconcile_domain("r-sec", "sec", store, wh, now=NOW)  # type: ignore[arg-type]
    assert len(store.for_run("r-sec")) == 3

    # If silver + quarantine differs from stg_sec__facts_curated, companyfacts fails.
    wh.counts[("silver", "sec_facts")] = 1_990
    rows_bad = reconcile_domain("r-sec-bad", "sec", store, wh, now=NOW)  # type: ignore[arg-type]
    cf_bad = {r.dataset: r for r in rows_bad}["companyfacts"]
    assert cf_bad.status == "failed"
    assert cf_bad.difference == -5


def test_crypto_reconciliation_per_product_and_quarantine():
    ok_rows = evaluate_crypto_reconciliation(
        "r-crypto",
        product_counts=[("BTC-USD", 1200, 1200), ("ETH-USD", 450, 450)],
        batch_invalid_rows=3,
        quarantine_rows=3,
        checked_at=NOW,
    )
    assert [r.dataset for r in ok_rows] == [
        "coinbase_trades:BTC-USD",
        "coinbase_trades:ETH-USD",
        "coinbase_trades_quarantine",
    ]
    assert all(r.status == "ok" and r.difference == 0 for r in ok_rows)

    bad_q = evaluate_crypto_reconciliation(
        "r-crypto-q",
        product_counts=[("BTC-USD", 1200, 1198)],
        batch_invalid_rows=3,
        quarantine_rows=2,
        checked_at=NOW,
    )
    assert bad_q[0].status == "failed"
    assert bad_q[0].difference == -2
    assert bad_q[1].status == "failed"
    assert bad_q[1].difference == -1

    empty = evaluate_crypto_reconciliation(
        "r-empty",
        product_counts=[],
        batch_invalid_rows=0,
        quarantine_rows=0,
        checked_at=NOW,
    )
    assert empty[0].dataset == "coinbase_trades"
    assert empty[0].status == "failed"
