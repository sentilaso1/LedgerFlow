"""Forward test: publish the fingerprint of each quarter's watchlist before its outcomes are known.

The entry names no bank. A year later the kept CSV can be checked against the fingerprint, which shows that
the list was not edited after the failures became public.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from typing import Any

FORECASTS_FILE = "forecasts.json"
SEALED_DIR = "sealed"
ROOT = Path(__file__).resolve().parents[2]
MIN_SHARE_OF_LAST_QUARTER = 0.97  # since 2001 the number of banks never fell by more than 1.6% in a quarter


def code_commit(root: Path = ROOT) -> str:
    """The commit that makes the list, so that anyone can rebuild it. Refuses code that is not in a commit."""

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()

    try:
        changed = git("status", "--porcelain", "--", "ledgerflow", "dbt")
        commit = git("rev-parse", "HEAD")
    except (OSError, subprocess.CalledProcessError) as exc:
        raise RuntimeError("sealing needs the git repository: the entry names the commit that made the list") from exc
    if changed:
        raise RuntimeError(f"commit the code before sealing, or nobody can rebuild the list:\n{changed}")
    return commit


def check_quarter_is_complete(banks: int, banks_last_quarter: int) -> None:
    """A seal cannot be taken back, so a quarter the FDIC has published only in part must not get one."""
    if banks < MIN_SHARE_OF_LAST_QUARTER * banks_last_quarter:
        raise RuntimeError(
            f"not sealed: {banks:,} banks in the newest quarter against {banks_last_quarter:,} in the one before. "
            "The FDIC has probably not published all reports yet. Load the data again in some days."
        )


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def keep_sealed_copies(lists_dir: Path, public_dir: Path) -> list[Path]:
    """Copy every private file that matches its fingerprint to `sealed/`, which later runs never write to.

    The working files are replaced by each run and change when the FDIC corrects a report. Without a copy a sealed quarter could no
    longer be scored. An existing copy is never touched.
    """
    kept = []
    for entry in read_forecasts(public_dir):
        for prefix, key in (("watchlist", "watchlist_sha256"), ("all_banks", "all_banks_sha256")):
            name = f"{prefix}_{entry['as_of_date']}.csv"
            source, copy = lists_dir / name, lists_dir / SEALED_DIR / name
            if key in entry and not copy.exists() and source.exists() and file_sha256(source) == entry[key]:
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(source, copy)
                kept.append(copy)
    return kept


def read_forecasts(public_dir: Path) -> list[dict[str, Any]]:
    target = public_dir / FORECASTS_FILE
    return json.loads(target.read_text(encoding="utf-8")) if target.exists() else []


def seal_all_banks(all_banks_path: Path, watchlist_path: Path, public_dir: Path, as_of_date: str, now: str) -> bool:
    """Add the fingerprint of the table of all scored banks to a sealed quarter, once.

    Refused when the kept watchlist is not the sealed one, so both files come from the same scoring.
    """
    entries = read_forecasts(public_dir)
    for entry in entries:
        if entry["as_of_date"] != as_of_date or "all_banks_sha256" in entry:
            continue
        if entry["watchlist_sha256"] != file_sha256(watchlist_path):
            return False
        entry["all_banks_sha256"] = file_sha256(all_banks_path)
        entry["all_banks_sealed_at"] = now
        (public_dir / FORECASTS_FILE).write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8", newline="\n")
        return True
    return False


def seal_forecast(csv_path: Path, public_dir: Path, entry: dict[str, Any]) -> bool:
    """Append `entry` with the CSV fingerprint. A quarter is sealed once: False when it already is."""
    target = public_dir / FORECASTS_FILE
    entries = json.loads(target.read_text(encoding="utf-8")) if target.exists() else []
    if any(e["as_of_date"] == entry["as_of_date"] for e in entries):
        return False
    entries.append({**entry, "watchlist_sha256": file_sha256(csv_path)})
    entries.sort(key=lambda e: e["as_of_date"])
    public_dir.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(entries, indent=2) + "\n", encoding="utf-8", newline="\n")
    return True


def verify_forecast(csv_path: Path, public_dir: Path, as_of_date: str) -> bool:
    """True when the kept CSV is the one sealed for `as_of_date`."""
    target = public_dir / FORECASTS_FILE
    entries = json.loads(target.read_text(encoding="utf-8")) if target.exists() else []
    return any(
        e["as_of_date"] == as_of_date and e["watchlist_sha256"] == file_sha256(csv_path) for e in entries
    )
