"""Freshness SLA evaluation against declared contract limits."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

from ledgerflow.contracts import get_contract
from ledgerflow.ops.domains import (
    SLA_BASIS_DATA_DATE,
    SLA_BASIS_INGESTED_AT,
    SLA_BASIS_LAST_LOAD,
    SlaDatasetSpec,
    get_domain,
)
from ledgerflow.ops.store import OpsStore, SlaRecord, utcnow
from ledgerflow.ops.warehouse import Warehouse

_US_PER_HOUR = 3_600_000_000


def ensure_utc(ts: datetime) -> datetime:
    """Normalize a datetime to UTC (naive values are treated as UTC)."""
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def end_of_day_utc(day: date) -> datetime:
    """Return `00:00:00 UTC` at the end of `day` (i.e. start of `day + 1`)."""
    if isinstance(day, datetime):
        day = ensure_utc(day).date()
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc) + timedelta(days=1)


def parse_observed_date(raw: date | datetime | str | None) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return end_of_day_utc(ensure_utc(raw).date())
    if isinstance(raw, date):
        return end_of_day_utc(raw)
    if isinstance(raw, str):
        text = raw.strip()
        return end_of_day_utc(date.fromisoformat(text[:10])) if text else None
    raise TypeError(f"unsupported date value: {raw!r}")


def parse_observed_timestamp(raw: datetime | str | None) -> datetime | None:
    if raw is None:
        return None
    if isinstance(raw, datetime):
        return ensure_utc(raw)
    if isinstance(raw, str):
        text = raw.strip()
        return ensure_utc(datetime.fromisoformat(text)) if text else None
    raise TypeError(f"unsupported timestamp value: {raw!r}")


def evaluate_sla_spec(
    run_id: str,
    spec: SlaDatasetSpec,
    *,
    sla_hours: int,
    observed_raw: date | datetime | str | None,
    last_successful_run: datetime | None,
    checked_at: datetime,
) -> SlaRecord:
    """Evaluate freshness SLA for one dataset without I/O. Boundary `age == sla_hours` is met."""
    checked_utc = ensure_utc(checked_at)
    sla_dec = Decimal(sla_hours)

    if spec.basis == SLA_BASIS_DATA_DATE:
        observed_at = parse_observed_date(observed_raw)
    elif spec.basis == SLA_BASIS_LAST_LOAD:
        manifest_ts = parse_observed_timestamp(observed_raw)  # type: ignore[arg-type]
        run_ts = ensure_utc(last_successful_run) if last_successful_run is not None else None
        candidates = [t for t in (manifest_ts, run_ts) if t is not None]
        observed_at = max(candidates) if candidates else None
    elif spec.basis == SLA_BASIS_INGESTED_AT:
        observed_at = parse_observed_timestamp(observed_raw)  # type: ignore[arg-type]
    else:
        raise ValueError(f"unsupported SLA basis: {spec.basis!r}")

    if observed_at is None:
        return SlaRecord(
            run_id=run_id,
            dataset=spec.contract_name,
            basis=spec.basis,
            observed_at=None,
            age_hours=None,
            sla_hours=sla_dec,
            met=False,
            checked_at=checked_utc,
        )

    delta = checked_utc - observed_at
    total_us = max(0, (delta.days * 86_400 + delta.seconds) * 1_000_000 + delta.microseconds)
    limit_us = sla_hours * _US_PER_HOUR
    met = total_us <= limit_us
    age_hours = (Decimal(total_us) / Decimal(_US_PER_HOUR)).quantize(Decimal("0.0001"))
    return SlaRecord(
        run_id=run_id,
        dataset=spec.contract_name,
        basis=spec.basis,
        observed_at=observed_at,
        age_hours=age_hours,
        sla_hours=sla_dec,
        met=met,
        checked_at=checked_utc,
    )


def check_domain_sla(
    run_id: str,
    domain_name: str,
    store: OpsStore,
    warehouse: Warehouse,
    *,
    now: datetime | None = None,
) -> list[SlaRecord]:
    """Query Trino and `ops.pipeline_runs`, evaluate SLA for `domain_name`, and persist results."""
    domain = get_domain(domain_name)
    checked_at = now or utcnow()

    manifest_datasets = [
        s.manifest_dataset for s in domain.sla_datasets if s.manifest_dataset is not None
    ]
    manifest_stats = (
        warehouse.manifest_dataset_stats(manifest_datasets) if manifest_datasets else {}
    )
    need_last_run = any(s.basis == SLA_BASIS_LAST_LOAD for s in domain.sla_datasets)
    last_run_at = store.last_successful_run_at(domain.name) if need_last_run else None

    records: list[SlaRecord] = []
    for spec in domain.sla_datasets:
        contract = get_contract(spec.contract_name)
        observed_raw: date | datetime | str | None = None
        if spec.basis == SLA_BASIS_LAST_LOAD and spec.manifest_dataset is not None:
            stat = manifest_stats.get(spec.manifest_dataset)
            observed_raw = stat.last_finished_at if stat else None
        elif spec.table_schema is not None and spec.table_name is not None and spec.column_name is not None:
            observed_raw = warehouse.max_value(spec.table_schema, spec.table_name, spec.column_name)

        records.append(
            evaluate_sla_spec(
                run_id,
                spec,
                sla_hours=contract.freshness_sla_hours,
                observed_raw=observed_raw,
                last_successful_run=last_run_at,
                checked_at=checked_at,
            )
        )

    store.upsert_sla_results(records)
    return records
