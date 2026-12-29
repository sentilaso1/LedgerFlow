"""CLI: python -m ledgerflow.serving {rebuild,verify,bench}."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ledgerflow.serving import bench, build, verify
from ledgerflow.serving.client import ClickHouseClient, load_clickhouse_settings
from ledgerflow.serving.store import ServingStore
from ledgerflow.serving.trino import QueryFn, trino_query_fn


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for `python -m ledgerflow.serving`."""
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.serving")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("rebuild", help="load the idle colour from published snapshots, verify, switch")
    sub.add_parser("verify", help="compare the live colour with Trino at its recorded snapshots")
    p_bench = sub.add_parser("bench", help="time fixed queries on Trino and ClickHouse")
    p_bench.add_argument("--runs", type=int, default=20)
    p_bench.add_argument("--out", type=Path, default=Path("reports/clickhouse_bench.json"))
    return parser


def _live_build(client: ClickHouseClient, store: ServingStore) -> tuple[str, dict[str, int]]:
    """The live colour and the snapshot ids of the build that filled it."""
    colour = build.live_colour(client)
    if colour is None:
        raise RuntimeError("nothing is live yet: run `rebuild` first")
    details = store.latest_success(colour)
    if not details:
        raise RuntimeError(f"no successful build of {colour} is recorded in ops.serving_builds")
    return colour, {name: int(value) for name, value in details["snapshots"].items()}


def main(
    argv: list[str] | None = None,
    *,
    client: ClickHouseClient | None = None,
    store: ServingStore | None = None,
    trino: QueryFn | None = None,
    lake: build.LakeSettings | None = None,
) -> int:
    """Execute one serving subcommand and return its process exit code."""
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        return 0 if exc.code is None else 2

    if args.command == "bench" and args.runs < 1:
        print("usage error: --runs must be >= 1", file=sys.stderr)
        return 2
    try:
        client = client or ClickHouseClient(load_clickhouse_settings())
        store = store or ServingStore.from_env()
        trino = trino or trino_query_fn()

        if args.command == "rebuild":
            outcome = build.rebuild(client, store, trino, lake or build.load_lake_settings())
            if not outcome.ok:
                print(f"[rebuild] {outcome.build_id} FAILED, live colour unchanged: {outcome.error}")
                return 1
            print(f"[rebuild] {outcome.build_id} {outcome.colour} is live")
            return 0

        colour, snapshots = _live_build(client, store)
        if args.command == "verify":
            results = [
                verify.check_serving_views(client, colour),
                *verify.verify_colour(client, trino, colour, snapshots),
            ]
            for result in results:
                print(result.line())
            return 0 if all(result.ok for result in results) else 1

        publications = store.current_publications()
        moved = sorted(
            name
            for name, snapshot in snapshots.items()
            if name not in publications or publications[name].snapshot_id != snapshot
        )
        if moved:
            print(f"[bench] WARNING published snapshots moved since the build: {', '.join(moved)}")
        context = {"colour": colour, "snapshots": snapshots, "snapshots_moved": moved}
        return 0 if bench.run_bench(client, trino, args.runs, args.out, context=context) else 1
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
