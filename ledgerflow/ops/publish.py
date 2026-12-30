"""Publish gate: verify DQ and reconciliation, then pin `published` views to Iceberg snapshots."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime

from ledgerflow.ops.dbt_results import PASSING_GATE_STATUSES
from ledgerflow.ops.domains import GoldTable, get_domain, other_owners
from ledgerflow.ops.store import (
    DqRecord,
    OpsStore,
    PublicationRecord,
    ReconciliationRecord,
    utcnow,
)
from ledgerflow.ops.warehouse import Warehouse


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    reason: str


@dataclass(frozen=True)
class PublishOutcome:
    allowed: bool
    reason: str
    publications: list[PublicationRecord]
    held: dict[str, str] = field(default_factory=dict)  # table -> why its view was left on the old snapshot


def evaluate_publish_gate(
    dq_results: Sequence[DqRecord],
    recon_results: Sequence[ReconciliationRecord],
) -> GateDecision:
    """Pure publish-gate decision from a run's DQ and reconciliation records."""
    if not dq_results:
        return GateDecision(False, "no dq_results recorded for run")

    bad_dq = [r for r in dq_results if r.status not in PASSING_GATE_STATUSES]
    if bad_dq:
        preview = ", ".join(f"{r.node}:{r.status}" for r in bad_dq[:5])
        suffix = f" (+{len(bad_dq) - 5} more)" if len(bad_dq) > 5 else ""
        return GateDecision(
            False,
            f"dbt results have {len(bad_dq)} failed/error/skipped node(s): {preview}{suffix}",
        )

    if not recon_results:
        return GateDecision(False, "no reconciliation_results recorded for run")

    bad_recon = [r for r in recon_results if r.status != "ok"]
    if bad_recon:
        datasets = ", ".join(r.dataset for r in bad_recon)
        return GateDecision(False, f"reconciliation failed for dataset(s): {datasets}")

    return GateDecision(True, "ok")


def waiting_for(gold: GoldTable, domain: str, store: OpsStore) -> str:
    """Why a table shared with another domain has to wait, or "" when it can be built and published.

    A table built from two domains is only as good as the other domain's last run. On an empty lake that
    domain has no tables yet, so building the shared table would fail the first run of either domain.
    """
    reasons = []
    for owner in other_owners(gold, domain):
        status = store.latest_finished_status(owner)
        if status is None:
            reasons.append(f"{owner}, which has not run yet")
        elif status != "success":
            reasons.append(f"{owner}, whose last run failed")
    return " and ".join(reasons)


def held_models(domain_name: str, store: OpsStore) -> list[str]:
    """dbt selectors (model and everything after it) to leave out of this domain's build for now."""
    domain = get_domain(domain_name)
    return [f"{gold.name}+" for gold in domain.gold_tables if waiting_for(gold, domain.name, store)]


def publish_domain(
    run_id: str,
    domain_name: str,
    store: OpsStore,
    warehouse: Warehouse,
    *,
    now: datetime | None = None,
) -> PublishOutcome:
    """Check the publish gate; if passed, resolve all snapshots first, update views, and record."""
    domain = get_domain(domain_name)
    dq_results = store.get_dq_results(run_id)
    recon_results = store.get_reconciliation_results(run_id)
    decision = evaluate_publish_gate(dq_results, recon_results)
    if not decision.allowed:
        return PublishOutcome(allowed=False, reason=decision.reason, publications=[])

    # Phase 1: resolve every snapshot id and snapshot row count before touching any view.
    resolved: list[tuple[GoldTable, int, int]] = []
    held: dict[str, str] = {}
    for gold in domain.gold_tables:
        waiting = waiting_for(gold, domain.name, store)
        if waiting:
            held[gold.qualified_name] = f"also built from {waiting}"
            continue
        snapshot_id = warehouse.current_snapshot_id(gold.schema, gold.name)
        if snapshot_id is None:
            raise RuntimeError(f"no current 'main' snapshot found for {gold.trino_table}")
        snap_count = warehouse.snapshot_row_count(gold.schema, gold.name, snapshot_id)
        resolved.append((gold, snapshot_id, snap_count))

    # Phase 2: create views in `published` and verify counts read through each view.
    warehouse.ensure_published_schema()
    previous = store.get_current_publications()
    moved: list[GoldTable] = []
    try:
        for gold, snapshot_id, expected_count in resolved:
            moved.append(gold)
            warehouse.create_published_view(gold, snapshot_id)
            view_count = warehouse.published_view_row_count(gold)
            if view_count != expected_count:
                raise RuntimeError(
                    f"{gold.published_view} count ({view_count}) != snapshot {snapshot_id} "
                    f"count ({expected_count})"
                )
    except Exception:
        # Users must not see half of a release: put the views already moved back on their last good snapshot.
        for gold in moved:
            old = previous.get(gold.qualified_name)
            if old is not None:
                warehouse.create_published_view(gold, old.snapshot_id)
        raise

    # Phase 3: persist all publications in one transaction.
    published_at = now or utcnow()
    publications = [
        PublicationRecord(
            run_id=run_id,
            domain=domain.name,
            table_name=gold.qualified_name,
            snapshot_id=snapshot_id,
            row_count=expected_count,
            reason="publish",
            published_at=published_at,
        )
        for gold, snapshot_id, expected_count in resolved
    ]
    store.record_publications(publications)
    return PublishOutcome(allowed=True, reason="published", publications=publications, held=held)
