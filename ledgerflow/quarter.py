"""The quarterly run in three commands, with a person between the last two.

python -m ledgerflow.quarter status     is a new quarter out, is it complete, until when can its list be sealed? Needs only the internet
python -m ledgerflow.quarter prepare    load, test, publish locally, score, and write a preview. Nothing is sealed
python -m ledgerflow.quarter approve    after reading the preview: seal the list, score the old ones, commit. --push publishes the seal

A seal is final, so `prepare` never seals, and `approve` refuses when code or data changed since the preview. The steps and what to do when one
fails are in docs/runbooks/new-bank-quarter.md. The workflow new-quarter.yml runs `status` twice a week and opens an issue.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import subprocess
import sys
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from ledgerflow.watch import seal

ROOT = Path(__file__).resolve().parents[1]
PUBLIC_DIR = ROOT / "docs" / "watch"
PREVIEW_DIR = ROOT / "reports" / "watch" / "preview"  # gitignored: it names banks that are open
LIST_LAG_DAYS = 90
COMPOSE = ["docker", "compose", "--env-file", ".env", "-f", "infra/docker-compose.yml", "--profile", "core"]


def quarter_state(banks_by_report_date: dict[str, int], sealed_list_days: list[str], today: date) -> dict[str, Any]:
    """What the FDIC has, against what is sealed. `state`: sealed, partial, ready or late."""
    days = sorted(banks_by_report_date)
    if len(days) < 2:
        raise ValueError("the FDIC returned fewer than two quarters")
    newest, before = days[-1], days[-2]
    report_day = datetime.strptime(newest, "%Y%m%d").date()
    list_day = report_day + timedelta(days=LIST_LAG_DAYS)
    banks, banks_before = banks_by_report_date[newest], banks_by_report_date[before]
    out = {"report_date": report_day.isoformat(), "list_day": list_day.isoformat(), "banks": banks, "banks_quarter_before": banks_before, "days_left": (list_day - today).days}
    if list_day.isoformat() in sealed_list_days:
        state, text = "sealed", f"The list of {list_day} is sealed. The FDIC has no newer quarter."
    elif banks < seal.MIN_SHARE_OF_LAST_QUARTER * banks_before:
        state, text = "partial", f"{banks:,} banks so far, {banks_before:,} the quarter before. Wait some days."
    elif today >= list_day:
        state, text = "late", f"The list day {list_day} has come: some outcomes may be known already. A seal now proves less, say so when publishing it."
    else:
        state, text = "ready", f"{banks:,} banks reported. Seal before {list_day}, {(list_day - today).days} days from now."
    return {**out, "state": state, "text": text}


def banks_by_report_date() -> dict[str, int]:
    from ledgerflow.ingest import fdic
    from ledgerflow.ingest.http import JsonClient

    rows = fdic.records_of(JsonClient().get_json(fdic.agg_url()).payload)
    return {str(r["REPDTE"]): int(r["count"]) for r in rows}


def current_state() -> dict[str, Any]:
    sealed = [e["as_of_date"] for e in seal.read_forecasts(PUBLIC_DIR)]
    return quarter_state(banks_by_report_date(), sealed, datetime.now(timezone.utc).date())


def preview_summary(old: dict[str, Any], new: dict[str, Any], last_seal: dict[str, Any], lists_dir: Path, commit: str) -> tuple[str, dict[str, str]]:
    """What a person should look at before sealing, and the fingerprints that `approve` checks. Names no bank."""
    newest = max(lists_dir.glob("watchlist_*.csv"))
    day = newest.stem.removeprefix("watchlist_")
    with (lists_dir / f"all_banks_{day}.csv").open(encoding="utf-8", newline="") as handle:
        chances = [float(row["chance_of_failing_within_12_months_pct"]) / 100 for row in csv.DictReader(handle)]

    def caught(b: dict[str, Any]) -> str:
        return f"{b['backtest']['headline_caught_since_2014']} of {b['backtest']['headline_failed_since_2014']}"

    lines = [
        f"# Preview of the list of {day}\n",
        "| | Published now | This run |",
        "| --- | ---: | ---: |",
        f"| Failures since 2014 that were on a list of 25 | {caught(old)} | {caught(new)} |",
        f"| Banks scored | {last_seal['banks_scored']:,} | {len(chances):,} |",
        f"| Failures expected within 12 months | {last_seal['expected_failures_within_12m']:.2f} | {sum(chances):.2f} |",
        "",
        f"Code: commit `{commit}`. Read `{newest.with_suffix('.html').name}` in this folder before you approve.",
        "",
        "Look twice if the first row fell by more than 2, if the number of banks fell by more than 2%, or if the expected failures doubled.",
    ]
    marks = {"as_of_date": day, "commit": commit, "watchlist_sha256": seal.file_sha256(newest)}
    return "\n".join(lines) + "\n", marks


def ready_to_approve(marks: dict[str, str], commit: str, snapshot_now: str | None = None) -> None:
    if marks["commit"] != commit:
        raise RuntimeError(f"the code changed since the preview ({marks['commit'][:7]} -> {commit[:7]}). Run `prepare` again.")
    if marks.get("snapshots") != snapshot_now:
        raise RuntimeError("the published data changed since the preview. Run `prepare` again.")


def published_snapshots() -> str:
    from ledgerflow.watch import store

    return hashlib.sha256(json.dumps(store.resolve_published_snapshots(), sort_keys=True).encode()).hexdigest()


def prepare(run: Callable[..., Any]) -> int:
    state = current_state()
    print(f"[quarter] {state['text']}")
    if state["state"] in ("sealed", "partial"):
        return 1
    commit = seal.code_commit()
    run([*COMPOSE, "up", "-d", "--wait"])
    run([sys.executable, "-m", "ledgerflow.quickstart", "--no-watchlist"])
    public = PREVIEW_DIR / "public"
    run([sys.executable, "-m", "ledgerflow.watch", "run", "--out-dir", str(PREVIEW_DIR), "--public-dir", str(public)])
    old, new = (json.loads((d / "backtest.json").read_text(encoding="utf-8")) for d in (PUBLIC_DIR, public))
    text, marks = preview_summary(old, new, seal.read_forecasts(PUBLIC_DIR)[-1], PREVIEW_DIR, commit)
    if marks["as_of_date"] != state["list_day"]:
        raise RuntimeError(f"the newest list is of {marks['as_of_date']}, not of {state['list_day']}: the new reports did not arrive")
    marks["snapshots"] = published_snapshots()
    (PREVIEW_DIR / "summary.md").write_text(text, encoding="utf-8", newline="\n")
    (PREVIEW_DIR / "marks.json").write_text(json.dumps(marks, indent=2) + "\n", encoding="utf-8", newline="\n")
    print(f"\n{text}\nNothing is sealed. To seal this list: python -m ledgerflow.quarter approve")
    return 0


def approve(run: Callable[..., Any], *, push: bool) -> int:
    path = PREVIEW_DIR / "marks.json"
    if not path.exists():
        raise RuntimeError("no preview to approve. Run `prepare` first.")
    marks = json.loads(path.read_text(encoding="utf-8"))
    ready_to_approve(marks, seal.code_commit(), published_snapshots())
    watch = [sys.executable, "-m", "ledgerflow.watch"]
    run([*watch, "run", "--seal"])
    entry = next((e for e in seal.read_forecasts(PUBLIC_DIR) if e["as_of_date"] == marks["as_of_date"]), None)
    if entry is None or entry["watchlist_sha256"] != marks["watchlist_sha256"]:
        raise RuntimeError("the sealed list is not the one in the preview. Nothing is committed. Compare both files; `git checkout docs/watch` undoes the seal.")
    for command in ("score", "demo", "check"):
        run([*watch, command])
    run(["git", "add", "docs/watch", "docs/demo"])
    run(["git", "commit", "-m", f"data: bank list of {marks['as_of_date']} sealed"])
    if push:
        run(["git", "push"])
    path.unlink(missing_ok=True)  # a preview is approved once
    print("\n[quarter] Sealed and committed" + (" and pushed." if push else ". The seal counts from the day it is public: git push"))
    print("[quarter] Now copy reports/watch/sealed to a second place, then steps 4 and 5 of docs/runbooks/new-bank-quarter.md.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.quarter", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("status").add_argument("--json", action="store_true", help="one line of JSON, for the workflow")
    sub.add_parser("prepare")
    sub.add_parser("approve").add_argument("--push", action="store_true", help="push the commit with the seal")
    args = parser.parse_args(argv)

    def run(command: list[str]) -> None:
        print(f"\n$ {' '.join(command)}", flush=True)
        subprocess.run(command, cwd=ROOT, check=True)

    try:
        if args.command == "status":
            state = current_state()
            print(json.dumps(state) if args.json else f"{state['state']}: {state['text']}")
            return 0
        return prepare(run) if args.command == "prepare" else approve(run, push=args.push)
    except subprocess.CalledProcessError as exc:
        after = {
            "prepare": "Nothing is sealed. Fix the cause and run `prepare` again.",
            "approve": "If it printed `sealed`, the seal is in docs/watch but not committed. Fix the cause and run `approve` again: it goes on with the same seal.",
        }[args.command]
        print(f"FAILED: the command above ended with {exc.returncode}. {after}", file=sys.stderr)
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
