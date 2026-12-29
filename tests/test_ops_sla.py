from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from ledgerflow.contracts import get_contract
from ledgerflow.ops.domains import (
    SLA_BASIS_DATA_DATE,
    SLA_BASIS_LAST_LOAD,
    SlaDatasetSpec,
    get_domain,
)
from ledgerflow.ops.sla import check_domain_sla, end_of_day_utc, evaluate_sla_spec
from ledgerflow.ops.store import SlaRecord
from ledgerflow.ops.warehouse import ManifestDatasetStat


class _FakeSlaStore:
    def __init__(self, last_run: datetime | None = None) -> None:
        self.last_run = last_run
        self.rows: dict[tuple[str, str], SlaRecord] = {}

    def last_successful_run_at(self, domain: str) -> datetime | None:
        del domain
        return self.last_run

    def upsert_sla_results(self, records: Sequence[SlaRecord]) -> None:
        for rec in records:
            self.rows[(rec.run_id, rec.dataset)] = rec


class _FakeSlaWarehouse:
    def __init__(self) -> None:
        self.manifests: dict[str, ManifestDatasetStat] = {}
        self.max_vals: dict[tuple[str, str, str], Any] = {}

    def manifest_dataset_stats(self, datasets: Sequence[str]) -> dict[str, ManifestDatasetStat]:
        return {d: self.manifests[d] for d in datasets if d in self.manifests}

    def max_value(self, schema: str, table: str, column: str) -> Any:
        return self.max_vals.get((schema, table, column))


def test_sla_boundary_exact_limit_is_met_across_all_bases():
    # 1. data_date basis: age counted from end of that day UTC (start of next day UTC).
    data_spec = SlaDatasetSpec(
        contract_name="ecb_fx_daily",
        basis=SLA_BASIS_DATA_DATE,
        table_schema="silver",
        table_name="ecb_fx_daily",
        column_name="rate_date",
    )
    obs_day = date(2026, 12, 20)
    eod = end_of_day_utc(obs_day)
    assert eod == datetime(2026, 12, 21, 0, 0, 0, tzinfo=timezone.utc)

    at_limit = evaluate_sla_spec(
        "r1",
        data_spec,
        sla_hours=96,
        observed_raw=obs_day,
        last_successful_run=None,
        checked_at=eod + timedelta(hours=96),
    )
    assert at_limit.met is True
    assert at_limit.age_hours == Decimal("96.0000")

    over_limit = evaluate_sla_spec(
        "r1",
        data_spec,
        sla_hours=96,
        observed_raw=obs_day,
        last_successful_run=None,
        checked_at=eod + timedelta(hours=96, microseconds=1),
    )
    assert over_limit.met is False

    # Same-day check before midnight UTC clamps age at 0.
    same_day = evaluate_sla_spec(
        "r1",
        data_spec,
        sla_hours=96,
        observed_raw=obs_day,
        last_successful_run=None,
        checked_at=datetime(2026, 12, 20, 18, 0, 0, tzinfo=timezone.utc),
    )
    assert same_day.met is True
    assert same_day.age_hours == Decimal("0.0000")

    # 2. ingested_at basis: exact 1-hour limit is met; +1 microsecond misses.
    ing_spec = get_domain("crypto").sla_datasets[0]
    t0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
    ing_ok = evaluate_sla_spec(
        "r2",
        ing_spec,
        sla_hours=1,
        observed_raw=t0,
        last_successful_run=None,
        checked_at=t0 + timedelta(hours=1),
    )
    assert ing_ok.met is True
    assert ing_ok.age_hours == Decimal("1.0000")

    ing_miss = evaluate_sla_spec(
        "r2",
        ing_spec,
        sla_hours=1,
        observed_raw=t0,
        last_successful_run=None,
        checked_at=t0 + timedelta(hours=1, microseconds=1),
    )
    assert ing_miss.met is False


def test_last_successful_load_uses_newer_pipeline_run_or_manifest():
    sec_spec = SlaDatasetSpec(
        contract_name="sec_submissions",
        basis=SLA_BASIS_LAST_LOAD,
        manifest_dataset="submissions",
    )
    sla_hours = get_contract("sec_submissions").freshness_sla_hours  # 48h
    now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
    stale_manifest = now - timedelta(hours=sla_hours + 24)
    fresh_pipeline_run = now - timedelta(hours=sla_hours)  # exact boundary

    # Manifest is stale (unchanged partitions were skipped), but domain pipeline succeeded 48h ago.
    res = evaluate_sla_spec(
        "r-sec",
        sec_spec,
        sla_hours=sla_hours,
        observed_raw=stale_manifest,
        last_successful_run=fresh_pipeline_run,
        checked_at=now,
    )
    assert res.observed_at == fresh_pipeline_run
    assert res.met is True
    assert res.age_hours == Decimal(sla_hours)

    # No manifest and no prior successful run -> not met.
    missing = evaluate_sla_spec(
        "r-none",
        sec_spec,
        sla_hours=sla_hours,
        observed_raw=None,
        last_successful_run=None,
        checked_at=now,
    )
    assert missing.met is False
    assert missing.observed_at is None
    assert missing.age_hours is None


def test_check_domain_sla_reads_contracts_and_is_idempotent():
    now = datetime(2026, 12, 29, 12, 0, 0, tzinfo=timezone.utc)
    store = _FakeSlaStore()
    wh = _FakeSlaWarehouse()
    for spec in get_domain("macro").sla_datasets:
        assert spec.table_schema is not None
        assert spec.table_name is not None
        assert spec.column_name is not None
        wh.max_vals[(spec.table_schema, spec.table_name, spec.column_name)] = date(2026, 12, 28)

    rows = check_domain_sla("r-macro", "macro", store, wh, now=now)  # type: ignore[arg-type]
    assert len(rows) == 6
    assert all(r.met is True for r in rows)
    assert all(r.sla_hours == Decimal(get_contract(r.dataset).freshness_sla_hours) for r in rows)

    # Retry upserts on (run_id, dataset) without duplicating entries.
    check_domain_sla("r-macro", "macro", store, wh, now=now)  # type: ignore[arg-type]
    assert len(store.rows) == 6
