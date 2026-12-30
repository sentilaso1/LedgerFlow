"""Forward test: publish the fingerprint of each quarter's watchlist before its outcomes are known.

The entry names no bank. A year later the kept CSV can be checked against the fingerprint, which shows that
the list was not edited after the failures became public.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

FORECASTS_FILE = "forecasts.json"


def file_sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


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
