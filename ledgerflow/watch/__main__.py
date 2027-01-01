"""CLI: python -m ledgerflow.watch {run,score,demo,check}."""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ledgerflow.ops.store import OpsStore
from ledgerflow.watch import backtest, demo, model, report, scenario, seal, store, track, watchlist


def build_parser() -> argparse.ArgumentParser:
    """Create the argument parser for `python -m ledgerflow.watch`."""
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.watch")
    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser(
        "run",
        help="score published snapshots, write ds.bank_watch_scores, and render private/public reports",
    )
    p_run.add_argument("--out-dir", type=Path, default=Path("reports/watch"))
    p_run.add_argument("--public-dir", type=Path, default=Path("docs/watch"))
    p_run.add_argument("--no-write", action="store_true", help="skip writing ds.bank_watch_scores")
    p_run.add_argument(
        "--seal", action="store_true", help="publish the fingerprint of this quarter's watchlist (once per quarter)"
    )

    p_score = sub.add_parser("score", help="compare every sealed watchlist with the failures that followed")
    p_score.add_argument("--lists-dir", type=Path, default=Path("reports/watch"))
    p_score.add_argument("--public-dir", type=Path, default=Path("docs/watch"))

    p_demo = sub.add_parser("demo", help="write the data of the public replay page (failed banks only)")
    p_demo.add_argument("--out-dir", type=Path, default=Path("docs/demo"))
    p_demo.add_argument("--public-dir", type=Path, default=Path("docs/watch"), help="where backtest.json is")

    sub.add_parser(
        "check",
        help="verify ds.bank_watch_scores matches the currently published ds.bank_failure_features snapshot",
    )
    return parser


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _run_pipeline(
    *,
    out_dir: Path,
    public_dir: Path,
    no_write: bool,
    seal_quarter: bool,
    ops_store: OpsStore | None,
    catalog: Any | None,
    scored_at: datetime,
) -> int:
    t_start = time.monotonic()
    commit = seal.code_commit() if seal_quarter else None  # before the long part

    t0 = time.monotonic()
    inputs = store.load_published_inputs(ops_store=ops_store, catalog=catalog)
    print(
        f"[watch] loaded inputs rows={len(inputs.frame):,} "
        f"features_snapshot={inputs.features_snapshot_id} "
        f"solvency_snapshot={inputs.solvency_snapshot_id} ({time.monotonic() - t0:.1f}s)"
    )

    t0 = time.monotonic()
    scored_df = model.score_walk_forward(inputs.frame)
    latest_as_of = max(scored_df["as_of_date"])
    quarters = int(scored_df["as_of_date"].nunique())
    print(
        f"[watch] scored rows={len(scored_df):,} quarters={quarters} "
        f"latest_as_of={latest_as_of.isoformat()} ({time.monotonic() - t0:.1f}s)"
    )

    if seal_quarter:
        sizes = scored_df.groupby("as_of_date").size().sort_index()
        if len(sizes) > 1:
            seal.check_quarter_is_complete(int(sizes.iloc[-1]), int(sizes.iloc[-2]))

    t0 = time.monotonic()
    bt = backtest.run_backtest(scored_df)
    watch_df = watchlist.build_watchlist(scored_df)
    all_banks = watchlist.lookup_table(scored_df)
    print(
        f"[watch] backtest caught_25={bt.headline_caught_since_2014}/{bt.headline_failed_since_2014} "
        f"watchlist_rows={len(watch_df):,} ({time.monotonic() - t0:.1f}s)"
    )

    scores_table_df = store.build_watch_scores_frame(
        scored_df,
        features_snapshot_id=inputs.features_snapshot_id,
        solvency_snapshot_id=inputs.solvency_snapshot_id,
        scored_at=scored_at,
    )
    store.validate_watch_scores(scores_table_df, expected_rows=inputs.expected_scored_rows)

    if no_write:
        print(f"[watch] validated {len(scores_table_df):,} rows (--no-write: table commit skipped)")
    else:
        t0 = time.monotonic()
        written = store.write_watch_scores(
            scores_table_df,
            expected_rows=inputs.expected_scored_rows,
            catalog=catalog,
        )
        print(f"[watch] wrote {store.WATCH_SCORES_TABLE} rows={written:,} ({time.monotonic() - t0:.1f}s)")

    t0 = time.monotonic()
    lookup = watchlist.lookup_payload(scored_df)
    report_date = latest_as_of - timedelta(days=report.REPORTING_LAG_DAYS)
    figures = store.load_scenario_frame(report_date, ops_store=ops_store, catalog=catalog)
    if figures is not None:
        lookup["scenario"] = scenario.payload(figures)
    watch_result = report.WatchResult(
        as_of_date=latest_as_of,
        scored_rows=len(scored_df),
        scored_quarters=quarters,
        features_snapshot_id=inputs.features_snapshot_id,
        solvency_snapshot_id=inputs.solvency_snapshot_id,
        failures_snapshot_id=inputs.failures_snapshot_id,
        scored_at=scored_at,
        backtest=bt,
        watchlist=watch_df,
        banks_scored=len(all_banks),
        expected_failures=float(scored_df.loc[scored_df["as_of_date"] == latest_as_of, "score"].sum()),
        lookup=lookup,
        regulatory_capital=dict(zip(all_banks["fdic_cert"], all_banks["regulatory_capital_pct"], strict=True)),
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    seal.keep_sealed_copies(out_dir, public_dir)  # before this run replaces the working files
    as_of_tag = latest_as_of.isoformat()
    private_html_path = out_dir / f"watchlist_{as_of_tag}.html"
    private_csv_path = out_dir / f"watchlist_{as_of_tag}.csv"
    private_html_path.write_text(report.render(watch_result, public=False), encoding="utf-8")
    watch_df.to_csv(private_csv_path, index=False, lineterminator="\n")
    all_banks.to_csv(out_dir / f"all_banks_{as_of_tag}.csv", index=False, lineterminator="\n")

    public_dir.mkdir(parents=True, exist_ok=True)
    public_html_path = public_dir / "index.html"
    public_json_path = public_dir / "backtest.json"
    public_html_path.write_text(report.render(watch_result, public=True), encoding="utf-8")
    public_json_path.write_text(
        json.dumps(watch_result.to_public_dict(), indent=2) + "\n",
        encoding="utf-8",
    )
    print(
        f"[watch] wrote {private_html_path}, {private_csv_path}, "
        f"{public_html_path}, {public_json_path} ({time.monotonic() - t0:.1f}s; "
        f"total {time.monotonic() - t_start:.1f}s)"
    )
    if seal_quarter:
        latest = scored_df.loc[scored_df["as_of_date"] == latest_as_of]
        entry = {
            "as_of_date": as_of_tag,
            "sealed_at": scored_at.isoformat(timespec="seconds"),
            "code_commit": commit,
            "banks_scored": int(len(latest)),
            "banks_to_review": int((watch_df["tier"] == "review").sum()),
            "banks_to_monitor": int((watch_df["tier"] == "monitor").sum()),
            "expected_failures_within_12m": round(float(latest["score"].sum()), 2),
            "features_snapshot_id": inputs.features_snapshot_id,
            "solvency_snapshot_id": inputs.solvency_snapshot_id,
        }
        if seal.seal_forecast(private_csv_path, public_dir, entry):
            print(f"[watch] sealed {as_of_tag} in {public_dir / seal.FORECASTS_FILE}")
        else:
            print(f"[watch] {as_of_tag} was already sealed; the first fingerprint stays")
        all_banks_path = out_dir / f"all_banks_{as_of_tag}.csv"
        if seal.seal_all_banks(all_banks_path, private_csv_path, public_dir, as_of_tag, entry["sealed_at"]):
            print(f"[watch] sealed the table of all scored banks for {as_of_tag}")
        for copy in seal.keep_sealed_copies(out_dir, public_dir):
            print(f"[watch] kept {copy}")
    return 0


def _score_sealed(
    lists_dir: Path, public_dir: Path, *, ops_store: OpsStore | None, catalog: Any | None
) -> int:
    failures, known_through = store.load_published_failures(ops_store=ops_store, catalog=catalog)
    quarters, problems = track.score_sealed(lists_dir, public_dir, failures, known_through)
    for q in quarters:
        print(
            f"[watch] {q.as_of_date} {q.status}: failed={len(q.failed)} caught={q.caught} "
            f"expected={q.expected_failures:.1f} ({q.expected_low} to {q.expected_high}), "
            f"window ends {q.window_ends}, failures known through {q.failures_known_through}"
        )
    for problem in problems:
        print(f"[watch] {problem}", file=sys.stderr)
    if quarters or problems:
        print(f"[watch] {track.summarize(quarters)['conclusion']}")
        data, page = track.write_public(public_dir, quarters, problems)
        print(f"[watch] wrote {data}, {page}")
    else:
        print("[watch] no sealed list yet: python -m ledgerflow.watch run --seal")
    return 1 if problems else 0


def _write_demo(out_dir: Path, public_dir: Path, *, ops_store: OpsStore | None, catalog: Any | None) -> int:
    inputs = store.load_published_inputs(ops_store=ops_store, catalog=catalog)
    failures, known_through = store.load_published_failures(ops_store=ops_store, catalog=catalog)
    scores = store.load_stored_scores(catalog)
    if set(scores["features_snapshot_id"]) != {inputs.features_snapshot_id}:
        raise RuntimeError("the stored scores belong to another snapshot: run `python -m ledgerflow.watch run` first")
    keys = ["cert", "as_of_date"]
    scored = inputs.frame.merge(scores.drop(columns="features_snapshot_id"), on=keys, validate="one_to_one")
    if len(scored) != len(scores):
        raise RuntimeError(f"{len(scores) - len(scored)} stored scores have no matching input row")
    payload = demo.build_payload(scored, failures, known_through)
    compared = demo.check_against_backtest(
        payload, json.loads((public_dir / "backtest.json").read_text(encoding="utf-8"))
    )
    path = demo.write_payload(payload, out_dir)
    print(
        f"[watch] wrote {path}: {len(payload['quarters'])} quarters, {len(payload['banks'])} failed banks, "
        f"{compared} totals equal to the backtest"
    )
    return 0


def main(
    argv: list[str] | None = None,
    *,
    ops_store: OpsStore | None = None,
    catalog: Any | None = None,
    now: datetime | None = None,
) -> int:
    """Execute one watch subcommand and return its process exit code."""
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        return 0 if exc.code is None else 2

    scored_at = now if now is not None else _utcnow()
    try:
        if args.command == "run":
            return _run_pipeline(
                out_dir=args.out_dir,
                public_dir=args.public_dir,
                no_write=bool(args.no_write),
                seal_quarter=bool(args.seal),
                ops_store=ops_store,
                catalog=catalog,
                scored_at=scored_at,
            )

        if args.command == "score":
            return _score_sealed(args.lists_dir, args.public_dir, ops_store=ops_store, catalog=catalog)

        if args.command == "demo":
            return _write_demo(args.out_dir, args.public_dir, ops_store=ops_store, catalog=catalog)

        t0 = time.monotonic()
        status = store.check_watch_scores(ops_store=ops_store, catalog=catalog)
        if not status.ok:
            print(f"FAILED: {status.detail}", file=sys.stderr)
            return 1
        print(
            f"[watch] check ok: {store.WATCH_SCORES_TABLE} rows={status.row_count:,} "
            f"features_snapshot_id={status.published_snapshot_id} ({time.monotonic() - t0:.1f}s)"
        )
        return 0
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
