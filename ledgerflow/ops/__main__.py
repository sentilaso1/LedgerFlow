"""CLI: python -m ledgerflow.ops <command> ..."""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta
from pathlib import Path

from ledgerflow.ops.dbt_results import record_dbt_results
from ledgerflow.ops.domains import DOMAINS
from ledgerflow.ops.maintenance import run_maintenance
from ledgerflow.ops.publish import held_models, publish_domain
from ledgerflow.ops.reconcile import reconcile_domain
from ledgerflow.ops.report import write_run_report
from ledgerflow.ops.sla import check_domain_sla
from ledgerflow.ops.store import OpsStore, PostgresOpsStore, utcnow
from ledgerflow.ops.warehouse import TrinoWarehouse, Warehouse

# A run that has been "running" for longer than this crashed without finish-run and no longer blocks others.
STALE_RUN = timedelta(hours=12)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.ops")
    sub = parser.add_subparsers(dest="command", required=True)
    domain_choices = list(DOMAINS)

    sub.add_parser("migrate", help="create ops schema, tables, and views if they do not exist")

    p_start = sub.add_parser("start-run", help="record the start of a domain pipeline run")
    p_start.add_argument("--run-id", required=True)
    p_start.add_argument("--domain", required=True, choices=domain_choices)
    p_start.add_argument("--trigger", required=True)

    p_held = sub.add_parser("held-models", help="dbt models that wait for another domain's first good run")
    p_held.add_argument("--domain", required=True, choices=domain_choices)

    p_dbt = sub.add_parser("record-dbt", help="parse dbt run_results.json into ops.dq_results")
    p_dbt.add_argument("--run-id", required=True)
    p_dbt.add_argument("--results", required=True, type=Path)

    p_rec = sub.add_parser("reconcile", help="reconcile row counts for a domain")
    p_rec.add_argument("--run-id", required=True)
    p_rec.add_argument("--domain", required=True, choices=domain_choices)

    p_pub = sub.add_parser("publish", help="pin published Iceberg views to verified gold snapshots")
    p_pub.add_argument("--run-id", required=True)
    p_pub.add_argument("--domain", required=True, choices=domain_choices)

    p_sla = sub.add_parser("sla", help="evaluate freshness SLAs for a domain")
    p_sla.add_argument("--run-id", required=True)
    p_sla.add_argument("--domain", required=True, choices=domain_choices)
    p_sla.add_argument("--strict", action="store_true", help="exit 1 when any SLA is missed")

    p_fin = sub.add_parser("finish-run", help="record the terminal status of a pipeline run")
    p_fin.add_argument("--run-id", required=True)
    p_fin.add_argument("--status", required=True, choices=["success", "failed"])
    p_fin.add_argument("--error", default=None)

    p_late = sub.add_parser("record-late", help="record that an Airflow run passed its time limit")
    p_late.add_argument("--run-id", required=True, help="Airflow run id")
    p_late.add_argument("--domain", required=True, choices=domain_choices)
    p_late.add_argument("--limit-minutes", required=True, type=int)

    p_rep = sub.add_parser("report", help="write JSON and Markdown run reports")
    p_rep.add_argument("--run-id", required=True)
    p_rep.add_argument("--out", required=True, type=Path)

    p_maint = sub.add_parser("maintenance", help="compact and expire snapshots on safe tables")
    p_maint.add_argument("--retention-days", type=int, default=7)

    return parser


def _validate_args(args: argparse.Namespace) -> str | None:
    if hasattr(args, "run_id") and not str(args.run_id).strip():
        return "--run-id must not be empty"
    if hasattr(args, "trigger") and not str(args.trigger).strip():
        return "--trigger must not be empty"
    if args.command == "maintenance" and args.retention_days < 1:
        return "--retention-days must be >= 1"
    return None


def main(
    argv: list[str] | None = None,
    *,
    store: OpsStore | None = None,
    warehouse: Warehouse | None = None,
    now: datetime | None = None,
) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        return 0 if exc.code is None else 2

    usage_error = _validate_args(args)
    if usage_error is not None:
        print(f"usage error: {usage_error}", file=sys.stderr)
        return 2

    ops_store = store if store is not None else PostgresOpsStore.from_env()
    ts = now or utcnow()

    def get_warehouse() -> Warehouse:
        return warehouse if warehouse is not None else TrinoWarehouse.from_env()

    try:
        cmd = args.command
        if cmd == "migrate":
            ops_store.migrate()
            print("[migrate] ops schema and views ready")
            return 0

        if cmd == "start-run":
            # Gold tables are shared between domains, so only one batch domain may rebuild them at a time.
            blockers = [] if args.domain == "crypto" else ops_store.other_active_runs(args.run_id, ts - STALE_RUN)
            if blockers:
                print(f"[start-run] {args.run_id} WAIT: still running: {', '.join(blockers)}")
                return 1
            run = ops_store.start_run(args.run_id, args.domain, args.trigger, ts)
            print(f"[start-run] {run.run_id} domain={run.domain} trigger={run.trigger} status={run.status}")
            return 0

        if cmd == "held-models":
            print(" ".join(held_models(args.domain, ops_store)))
            return 0

        if cmd == "record-dbt":
            summary = record_dbt_results(args.run_id, args.results, ops_store)
            counts = ", ".join(f"{k}={v}" for k, v in summary.counts_by_status.items()) or "none"
            print(
                f"[record-dbt] {args.run_id} nodes={summary.total} ({counts}) "
                f"seconds={summary.total_seconds:.2f}"
            )
            for node in summary.failing_nodes:
                print(f"  FAIL {node.node} [{node.status}]: {node.message or ''}")
            return 0 if summary.passed else 1

        if cmd == "reconcile":
            records = reconcile_domain(args.run_id, args.domain, ops_store, get_warehouse(), now=ts)
            ok_count = sum(1 for r in records if r.status == "ok")
            print(f"[reconcile] {args.run_id} domain={args.domain} {ok_count}/{len(records)} ok")
            for r in records:
                print(
                    f"  {r.status.upper():<6} {r.dataset}: source={r.source_rows} "
                    f"bronze={r.bronze_rows} accountable={r.accountable_rows} "
                    f"silver={r.silver_rows} quarantine={r.quarantine_rows} diff={r.difference}"
                )
            all_ok = bool(records) and ok_count == len(records)
            return 0 if all_ok else 1

        if cmd == "publish":
            outcome = publish_domain(args.run_id, args.domain, ops_store, get_warehouse(), now=ts)
            if not outcome.allowed:
                print(f"[publish] {args.run_id} domain={args.domain} REFUSED: {outcome.reason}")
                return 1
            print(
                f"[publish] {args.run_id} domain={args.domain} published "
                f"{len(outcome.publications)} view(s)"
            )
            for table, why in outcome.held.items():
                print(f"  HELD {table}: {why}")
            for pub in outcome.publications:
                print(
                    f"  {pub.table_name} -> snapshot={pub.snapshot_id} rows={pub.row_count:,}"
                )
            return 0

        if cmd == "sla":
            sla_rows = check_domain_sla(args.run_id, args.domain, ops_store, get_warehouse(), now=ts)
            met_count = sum(1 for s in sla_rows if s.met)
            print(f"[sla] {args.run_id} domain={args.domain} {met_count}/{len(sla_rows)} met")
            for s in sla_rows:
                state = "MET" if s.met else "MISSED"
                age = f"{s.age_hours}h" if s.age_hours is not None else "n/a"
                print(f"  {state:<6} {s.dataset} ({s.basis}): age={age} limit={s.sla_hours}h")
            if args.strict and met_count < len(sla_rows):
                return 1
            return 0

        if cmd == "finish-run":
            finished = ops_store.finish_run(args.run_id, args.status, ts, error=args.error)
            print(f"[finish-run] {finished.run_id} status={finished.status}")
            return 0

        if cmd == "record-late":
            ops_store.migrate()
            ops_store.record_late_run(args.domain, args.run_id, args.limit_minutes, ts)
            print(f"[record-late] {args.run_id} domain={args.domain} still running after {args.limit_minutes} min")
            return 0

        if cmd == "report":
            json_path, md_path = write_run_report(args.run_id, args.out, ops_store, now=ts)
            print(f"[report] {args.run_id} wrote {json_path} and {md_path}")
            return 0

        if cmd == "maintenance":
            actions = run_maintenance(
                ops_store, get_warehouse(), retention_days=args.retention_days, now=ts
            )
            maintained = sum(1 for a in actions if a.action in ("maintained", "optimized"))
            skipped = sum(1 for a in actions if a.action == "skipped")
            print(
                f"[maintenance] retention={args.retention_days}d "
                f"acted={maintained} skipped={skipped}"
            )
            for act in actions:
                print(f"  {act.action.upper():<10} {act.table_name}: {act.reason}")
            return 0

        print(f"unknown command: {cmd}", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
