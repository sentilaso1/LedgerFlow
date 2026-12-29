"""Run report generation in JSON and Markdown formats, including failed runs."""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from ledgerflow.ops.dbt_results import summarize_dq_results
from ledgerflow.ops.publish import evaluate_publish_gate
from ledgerflow.ops.sla import ensure_utc
from ledgerflow.ops.store import (
    DqRecord,
    OpsStore,
    PipelineRun,
    PublicationRecord,
    ReconciliationRecord,
    SlaRecord,
    utcnow,
)


def _iso(ts: datetime | None) -> str | None:
    return ensure_utc(ts).isoformat() if ts is not None else None


def _md_cell(value: Any) -> str:
    if value is None:
        return "-"
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _fmt_int(value: int | None) -> str:
    return f"{value:,}" if value is not None else "-"


def derive_unpublished_reason(
    run: PipelineRun,
    dq_results: Sequence[DqRecord],
    recon_results: Sequence[ReconciliationRecord],
) -> str:
    """Explain why a run produced no publications."""
    decision = evaluate_publish_gate(dq_results, recon_results)
    if not decision.allowed:
        if run.error:
            return f"{decision.reason} (run error: {run.error})"
        return decision.reason
    if run.status == "failed":
        return f"run failed: {run.error}" if run.error else "run failed before publish completed"
    return "publish step has not run"


def build_report_data(
    run: PipelineRun,
    dq_results: Sequence[DqRecord],
    recon_results: Sequence[ReconciliationRecord],
    sla_results: Sequence[SlaRecord],
    publications: Sequence[PublicationRecord],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Assemble a JSON-serializable report dictionary without I/O."""
    end_ts = run.finished_at if run.finished_at is not None else (now or utcnow())
    duration_seconds = round(
        max(0.0, (ensure_utc(end_ts) - ensure_utc(run.started_at)).total_seconds()),
        3,
    )
    dq_summary = summarize_dq_results(dq_results)
    published = len(publications) > 0
    why_not = None if published else derive_unpublished_reason(run, dq_results, recon_results)

    return {
        "run": {
            "run_id": run.run_id,
            "domain": run.domain,
            "trigger": run.trigger,
            "status": run.status,
            "started_at": _iso(run.started_at),
            "finished_at": _iso(run.finished_at),
            "duration_seconds": duration_seconds,
            "error": run.error,
        },
        "reconciliation": [
            {
                "dataset": r.dataset,
                "source_rows": r.source_rows,
                "bronze_rows": r.bronze_rows,
                "accountable_rows": r.accountable_rows,
                "silver_rows": r.silver_rows,
                "quarantine_rows": r.quarantine_rows,
                "difference": r.difference,
                "status": r.status,
                "note": r.note,
                "checked_at": _iso(r.checked_at),
            }
            for r in recon_results
        ],
        "dbt": {
            "total": dq_summary.total,
            "passed": dq_summary.passed and dq_summary.total > 0,
            "total_seconds": dq_summary.total_seconds,
            "counts_by_status": dq_summary.counts_by_status,
            "non_pass_nodes": [
                {
                    "node": n.node,
                    "resource_type": n.resource_type,
                    "status": n.status,
                    "failures": n.failures,
                    "execution_seconds": round(n.execution_seconds, 3),
                    "message": n.message,
                }
                for n in dq_summary.non_pass_nodes
            ],
        },
        "sla": [
            {
                "dataset": s.dataset,
                "basis": s.basis,
                "observed_at": _iso(s.observed_at),
                "age_hours": float(s.age_hours) if s.age_hours is not None else None,
                "sla_hours": float(s.sla_hours),
                "met": s.met,
                "checked_at": _iso(s.checked_at),
            }
            for s in sla_results
        ],
        "publication": {
            "published": published,
            "why_not": why_not,
            "tables": [
                {
                    "table_name": p.table_name,
                    "snapshot_id": p.snapshot_id,
                    "row_count": p.row_count,
                    "reason": p.reason,
                    "published_at": _iso(p.published_at),
                }
                for p in publications
            ],
        },
    }


def render_report_json(data: dict[str, Any]) -> str:
    """Serialize report data as formatted JSON."""
    return json.dumps(data, indent=2, sort_keys=False) + "\n"


def render_report_markdown(data: dict[str, Any]) -> str:
    """Render report data as a Markdown document."""
    run = data["run"]
    lines: list[str] = [
        f"# Pipeline Run Report: {run['run_id']}",
        "",
        f"- **Domain:** `{run['domain']}`",
        f"- **Trigger:** `{run['trigger']}`",
        f"- **Status:** `{run['status']}`",
        f"- **Started:** `{run['started_at']}`",
        f"- **Finished:** `{run['finished_at'] or 'still running'}`",
        f"- **Duration:** `{run['duration_seconds']:.3f}s`",
    ]
    if run.get("error"):
        lines.append(f"- **Error:** {_md_cell(run['error'])}")

    lines.extend(["", "## Reconciliation (source = bronze = silver + quarantine)", ""])
    recon = data["reconciliation"]
    if not recon:
        lines.append("No reconciliation results recorded for this run.")
    else:
        lines.extend(
            [
                "| Dataset | Source | Bronze | Accountable | Silver | Quarantine | Diff | Status | Note |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |",
            ]
        )
        for row in recon:
            lines.append(
                f"| `{row['dataset']}` | {_fmt_int(row['source_rows'])} "
                f"| {_fmt_int(row['bronze_rows'])} | {_fmt_int(row['accountable_rows'])} "
                f"| {_fmt_int(row['silver_rows'])} | {_fmt_int(row['quarantine_rows'])} "
                f"| {_fmt_int(row['difference'])} | `{row['status']}` "
                f"| {_md_cell(row['note'])} |"
            )

    lines.extend(["", "## dbt Results", ""])
    dbt = data["dbt"]
    if dbt["total"] == 0:
        lines.append("No dbt results recorded for this run.")
    else:
        counts_str = ", ".join(f"`{k}`={v}" for k, v in dbt["counts_by_status"].items())
        lines.append(
            f"Total nodes: **{dbt['total']}** ({counts_str}), "
            f"execution time `{dbt['total_seconds']:.3f}s`."
        )
        lines.append("")
        non_pass = dbt["non_pass_nodes"]
        if not non_pass:
            lines.append("Every dbt node passed without warnings or failures.")
        else:
            lines.extend(
                [
                    "| Node | Type | Status | Failures | Seconds | Message |",
                    "| --- | --- | --- | ---: | ---: | --- |",
                ]
            )
            for node in non_pass:
                failures = str(node["failures"]) if node["failures"] is not None else "-"
                lines.append(
                    f"| `{node['node']}` | `{node['resource_type']}` | `{node['status']}` "
                    f"| {failures} | {node['execution_seconds']:.3f} "
                    f"| {_md_cell(node['message'])} |"
                )

    lines.extend(["", "## Freshness SLA", ""])
    sla = data["sla"]
    if not sla:
        lines.append("No SLA results recorded for this run.")
    else:
        lines.extend(
            [
                "| Dataset | Basis | Observed At | Age (h) | SLA (h) | Met |",
                "| --- | --- | --- | ---: | ---: | --- |",
            ]
        )
        for item in sla:
            age_str = f"{item['age_hours']:.2f}" if item["age_hours"] is not None else "-"
            met_str = "yes" if item["met"] else "no"
            lines.append(
                f"| `{item['dataset']}` | `{item['basis']}` "
                f"| `{item['observed_at'] or '-'}` | {age_str} "
                f"| {item['sla_hours']:.2f} | `{met_str}` |"
            )

    lines.extend(["", "## Publication", ""])
    pub = data["publication"]
    if not pub["published"]:
        lines.append(f"Not published: {_md_cell(pub['why_not'])}.")
    else:
        lines.extend(
            [
                "| Table | Snapshot ID | Rows | Reason | Published At |",
                "| --- | ---: | ---: | --- | --- |",
            ]
        )
        for item in pub["tables"]:
            lines.append(
                f"| `{item['table_name']}` | `{item['snapshot_id']}` "
                f"| {_fmt_int(item['row_count'])} | `{item['reason']}` "
                f"| `{item['published_at']}` |"
            )

    lines.append("")
    return "\n".join(lines)


def write_run_report(
    run_id: str,
    out_dir: Path,
    store: OpsStore,
    *,
    now: datetime | None = None,
) -> tuple[Path, Path]:
    """Build and write `<out_dir>/<run_id>.json` and `<out_dir>/<run_id>.md`."""
    run = store.get_run(run_id)
    if run is None:
        raise KeyError(f"unknown run_id: {run_id!r}")
    dq_results = store.get_dq_results(run_id)
    recon_results = store.get_reconciliation_results(run_id)
    sla_results = store.get_sla_results(run_id)
    publications = store.get_run_publications(run_id)

    data = build_report_data(
        run,
        dq_results,
        recon_results,
        sla_results,
        publications,
        now=now,
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / f"{run_id}.json"
    md_path = out_dir / f"{run_id}.md"
    json_path.write_text(render_report_json(data), encoding="utf-8")
    md_path.write_text(render_report_markdown(data), encoding="utf-8")
    return json_path, md_path
