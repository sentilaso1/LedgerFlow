"""From an empty lake to the bank watchlist in one command: python -m ledgerflow.quickstart

Runs the steps of the ledgerflow_fdic and ledgerflow_watch pipelines without Airflow, with the same checks: nothing is
published unless every dbt test passes and the row counts agree with the source. Safe to run again: unchanged data
is not downloaded twice.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from ledgerflow.ingest import load_env_file

ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "fdic"


def find_dbt() -> Path:
    """The dbt executable of the separate environment from the setup guide, or LEDGERFLOW_DBT_BIN."""
    explicit = os.environ.get("LEDGERFLOW_DBT_BIN")
    places = [Path(explicit)] if explicit else [
        ROOT / ".venv-dbt" / "bin" / "dbt",
        ROOT / ".venv-dbt" / "Scripts" / "dbt.exe",
    ]
    for place in places:
        if place.exists():
            return place
    raise FileNotFoundError(f"dbt not found (looked at {', '.join(map(str, places))}); see step 2 of the setup guide")


def child_env() -> dict[str, str]:
    """This environment plus `.env`, so dbt reads the same settings as the Python steps."""
    return {**load_env_file(ROOT / ".env"), **os.environ, "DBT_SEND_ANONYMOUS_USAGE_STATS": "false", "PYTHONUNBUFFERED": "1"}


class Steps:
    def __init__(self, env: dict[str, str]) -> None:
        self.env = env
        self.number = 0

    def run(self, title: str, command: list[str]) -> None:
        self.number += 1
        print(f"\n== {self.number}. {title}", flush=True)
        started = time.monotonic()
        subprocess.run(command, cwd=ROOT, env=self.env, check=True)
        print(f"== {self.number}. done in {time.monotonic() - started:.0f} s", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.quickstart", description=__doc__)
    parser.add_argument(
        "--no-watchlist", action="store_true", help="stop after publishing, for example to seal the quarter in a separate step"
    )
    args = parser.parse_args(argv)
    try:
        dbt = str(find_dbt())
    except FileNotFoundError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1

    run_id = f"{DOMAIN}-quickstart-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}"
    env = child_env()
    steps = Steps(env)
    ops = [sys.executable, "-m", "ledgerflow.ops"]
    this_run = ["--run-id", run_id]
    target = ROOT / "dbt" / "target" / "quickstart"
    started = False
    step = "start"
    try:
        steps.run("Prepare the run log", [*ops, "migrate"])
        steps.run("Start the run", [*ops, "start-run", *this_run, "--domain", DOMAIN, "--trigger", "manual"])
        started = True
        step = "ingest"
        steps.run(
            "Load every FDIC bank report since 1984 (13 to 37 minutes the first time)",
            [sys.executable, "-m", "ledgerflow.ingest", DOMAIN, *this_run],
        )
        step = "dbt"
        held = subprocess.run(
            [*ops, "held-models", "--domain", DOMAIN], cwd=ROOT, env=env, check=True, capture_output=True, text=True
        ).stdout.split()
        build = [dbt, "build", "--project-dir", "dbt", "--profiles-dir", "dbt", "--target-path", str(target)]
        build += ["--select", "staging.fdic+", *(["--exclude", *held] if held else [])]
        try:
            steps.run("Build and test the models", build)
        except subprocess.CalledProcessError:
            # The first wide scan after Trino has started can need 5 times the memory of later ones and go over the limit.
            # A failed data test fails again, so a second try lets nothing through.
            print("\nThe build failed. Trying once more: right after a start this can be a lack of memory in Trino.", flush=True)
            steps.run("Build and test the models, second try", build)
        step = "checks"
        steps.run("Record the test results", [*ops, "record-dbt", *this_run, "--results", str(target / "run_results.json")])
        steps.run("Compare row counts with the source", [*ops, "reconcile", *this_run, "--domain", DOMAIN])
        step = "publish"
        steps.run("Publish the checked tables", [*ops, "publish", *this_run, "--domain", DOMAIN])
        steps.run("Close the run", [*ops, "finish-run", *this_run, "--status", "success"])
        started = False
        if args.no_watchlist:
            print("\nDone. The checked tables are published.")
            return 0
        step = "watchlist"
        steps.run(
            "Score every bank and write the watchlist (about 5 minutes, without output)",
            [sys.executable, "-m", "ledgerflow.watch", "run", "--public-dir", "reports/watch/public"],
        )
    except (subprocess.CalledProcessError, KeyboardInterrupt) as exc:
        if started:
            subprocess.run(
                [*ops, "finish-run", *this_run, "--status", "failed", "--error", f"quickstart stopped at {step}"],
                cwd=ROOT,
                env=env,
                check=False,
            )
        reason = "stopped by you" if isinstance(exc, KeyboardInterrupt) else "see the message above"
        print(f"\nFAILED at step '{step}': {reason}. Fix it and run the same command again.", file=sys.stderr)
        return 1

    pages = sorted((ROOT / "reports" / "watch").glob("watchlist_*.html"))
    print(f"\nDone. Open this file in a browser: {pages[-1]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
