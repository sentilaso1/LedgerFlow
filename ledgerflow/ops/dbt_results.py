"""Parse dbt `run_results.json` artifacts and record node outcomes into `ops.dq_results`."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ledgerflow.ops.store import DqRecord, OpsStore

CLEAN_STATUSES: frozenset[str] = frozenset({"pass", "success"})
PASSING_GATE_STATUSES: frozenset[str] = frozenset({"pass", "success", "warn"})


@dataclass(frozen=True)
class DqSummary:
    """Aggregated outcome of a dbt run."""

    total: int
    counts_by_status: dict[str, int]
    non_pass_nodes: list[DqRecord]
    failing_nodes: list[DqRecord]
    total_seconds: float

    @property
    def passed(self) -> bool:
        return len(self.failing_nodes) == 0


def parse_run_results_payload(run_id: str, payload: dict[str, Any]) -> list[DqRecord]:
    """Convert a parsed `run_results.json` dictionary into `DqRecord` entries."""
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise ValueError("run_results.json must be a JSON object with a 'results' list")

    by_node: dict[str, DqRecord] = {}
    for entry in payload["results"]:
        if not isinstance(entry, dict):
            raise ValueError("each entry in run_results.json 'results' must be an object")
        node = str(entry.get("unique_id") or entry.get("node") or "").strip()
        if not node:
            raise ValueError("dbt result entry is missing 'unique_id'")
        resource_type = str(
            entry.get("resource_type") or (node.split(".", 1)[0] if "." in node else "unknown")
        ).strip()
        status = str(entry.get("status") or "").strip().lower()
        if not status:
            raise ValueError(f"dbt result entry {node!r} is missing 'status'")
        raw_failures = entry.get("failures")
        failures = int(raw_failures) if raw_failures is not None else None
        raw_exec = entry.get("execution_time", entry.get("execution_seconds", 0.0))
        execution_seconds = float(raw_exec) if raw_exec is not None else 0.0
        raw_msg = entry.get("message")
        message = str(raw_msg) if raw_msg is not None else None
        by_node[node] = DqRecord(
            run_id=run_id,
            node=node,
            resource_type=resource_type,
            status=status,
            failures=failures,
            execution_seconds=execution_seconds,
            message=message,
        )
    return list(by_node.values())


def load_run_results(run_id: str, path: Path) -> list[DqRecord]:
    """Read and parse a `run_results.json` file from disk."""
    payload = json.loads(path.read_text(encoding="utf-8"))
    return parse_run_results_payload(run_id, payload)


def summarize_dq_results(records: Sequence[DqRecord]) -> DqSummary:
    """Summarize node counts by status, non-pass nodes, and gate-failing nodes."""
    counts: dict[str, int] = {}
    non_pass: list[DqRecord] = []
    failing: list[DqRecord] = []
    total_seconds = 0.0
    for rec in records:
        counts[rec.status] = counts.get(rec.status, 0) + 1
        total_seconds += rec.execution_seconds
        if rec.status not in CLEAN_STATUSES:
            non_pass.append(rec)
        if rec.status not in PASSING_GATE_STATUSES:
            failing.append(rec)
    return DqSummary(
        total=len(records),
        counts_by_status=dict(sorted(counts.items())),
        non_pass_nodes=non_pass,
        failing_nodes=failing,
        total_seconds=round(total_seconds, 3),
    )


def record_dbt_results(run_id: str, results_path: Path, store: OpsStore) -> DqSummary:
    """Parse `results_path`, upsert rows into `ops.dq_results`, and return the summary."""
    records = load_run_results(run_id, results_path)
    store.upsert_dq_results(records)
    return summarize_dq_results(records)
