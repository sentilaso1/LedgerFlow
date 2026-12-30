"""Extracts 8-K notices of item 4.02 (earlier financial statements can no longer be relied on) from the SEC submissions file.

Usage: python scripts/experiments/nonreliance_notices.py OUT.csv
Reads the newest data/landing/sec/submissions/*/submissions.zip that `ingest sec` left on disk. Nothing is downloaded.
"""

from __future__ import annotations

import csv
import json
import re
import sys
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

WORKERS = 4


def notices(job: tuple[str, int]) -> list[tuple[str, str, str, str]]:
    path, part = job
    out = []
    with zipfile.ZipFile(path) as z:
        for name in z.namelist()[part::WORKERS]:
            raw = z.read(name)
            if b"4.02" not in raw:
                continue
            doc = json.loads(raw)
            recent = doc["filings"]["recent"] if "filings" in doc else doc
            cik = re.match(r"CIK(\d{10})", name).group(1)
            for form, day, items, accession in zip(
                recent["form"], recent["filingDate"], recent["items"], recent["accessionNumber"], strict=True):
                if form in ("8-K", "8-K/A") and "4.02" in items.split(","):
                    out.append((cik, day, form, accession))
    return out


def main() -> None:
    source = max(Path("data/landing/sec/submissions").glob("*/submissions.zip"))
    with ProcessPoolExecutor(WORKERS) as pool:
        rows = sorted({r for part in pool.map(notices, [(str(source), i) for i in range(WORKERS)]) for r in part})
    with Path(sys.argv[1]).open("w", newline="", encoding="utf-8") as f:
        csv.writer(f, lineterminator="\n").writerows([("cik", "filed", "form", "accession"), *rows])
    print(f"{source}: {len(rows):,} notices of {len({r[0] for r in rows}):,} companies, {rows[0][1]} on")


if __name__ == "__main__":
    main()
