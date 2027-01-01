"""CLI: python -m ledgerflow.cloud {push,verify}. AWS resources come from `infra/aws` first."""

from __future__ import annotations

import argparse
import json
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ledgerflow.cloud.aws import Athena, role_session
from ledgerflow.cloud.push import glue_catalog, push_table
from ledgerflow.cloud.verify import ask, verify_refusals, verify_table
from ledgerflow.ops.store import PostgresOpsStore
from ledgerflow.serving.trino import trino_query_fn

ATTEMPTS = 3


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.cloud")
    parser.add_argument("--profile", default=None, help="AWS CLI profile that may assume the ledgerflow roles")
    sub = parser.add_subparsers(dest="command", required=True)
    p_push = sub.add_parser("push", help="copy every published snapshot to S3 and Glue")
    p_push.add_argument("--workers", type=int, default=2)
    p_push.add_argument("--only", nargs="*", default=None, help="table names such as marts.fct_bank_quarter")
    p_verify = sub.add_parser("verify", help="compare every value with Trino as the analyst role, measure the cost")
    p_verify.add_argument("--runs", type=int, default=5)
    p_verify.add_argument("--out", type=Path, default=Path("reports/runs/aws_verify.json"))
    return parser


def _source_catalog():
    from ledgerflow.ingest import load_settings
    from ledgerflow.ingest.bronze import connect

    return connect(load_settings())


def _push(args: argparse.Namespace, publications: list) -> int:
    session, account = role_session("publisher", profile=args.profile)
    started = time.monotonic()
    wanted = [p for p in publications if not args.only or p.table_name in args.only]
    wanted.sort(key=lambda p: -p.row_count)

    def one(publication) -> str:
        for attempt in range(1, ATTEMPTS + 1):
            try:
                done = push_table(_source_catalog(), glue_catalog(session, account), publication)
                return "copied" if done else "already there"
            except Exception as exc:
                print(f"  RETRY  {publication.table_name} ({attempt}/{ATTEMPTS}): {str(exc)[-300:]}", flush=True)
        return "failed"

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        outcomes = Counter(pool.map(one, wanted))
    summary = ", ".join(f"{count} {outcome}" for outcome, count in outcomes.items())
    print(f"[push] tables: {summary}; {time.monotonic() - started:.0f} s")
    return 1 if outcomes["failed"] else 0


def _verify(args: argparse.Namespace, publications: list) -> int:
    session, _ = role_session("analyst", profile=args.profile)
    athena = Athena(session.client("athena"))
    trino = trino_query_fn()
    source = _source_catalog()
    checks = []
    for publication in publications:
        table = source.load_table(publication.table_name)
        snapshot = table.snapshot_by_id(publication.snapshot_id)
        columns = [(f.name, str(f.field_type)) for f in table.schemas()[snapshot.schema_id].fields]
        checks.append(verify_table(publication, columns, trino, athena))
        print(checks[-1].line(), flush=True)
    answers, costs = ask({p.table_name: p for p in publications}, trino, athena, args.runs)
    checks += answers + verify_refusals(athena)
    for check in checks[len(publications) :]:
        print(check.line())
    for cost in costs:
        print(f"  {cost}")
    failed = [c.name for c in checks if not c.ok]
    summary = {
        "checks": len(checks),
        "failed": failed,
        "queries": athena.queries,
        "scanned_gb": round(athena.scanned_bytes / 1e9, 3),
        "athena_usd_list_price": round(athena.usd, 4),
        "questions": costs,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(f"[verify] {len(checks) - len(failed)}/{len(checks)} ok, {athena.queries} queries, "
          f"{summary['scanned_gb']} GB read, ${summary['athena_usd_list_price']}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    publications = sorted(PostgresOpsStore.from_env().get_current_publications().values(), key=lambda p: p.table_name)
    try:
        return _push(args, publications) if args.command == "push" else _verify(args, publications)
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
