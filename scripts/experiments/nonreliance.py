"""Computes docs/experiments/2026-12-30-nonreliance-notices.md. Needs Trino, the published SEC tables and the notices.

Usage: python scripts/experiments/nonreliance_notices.py notices.csv
       python scripts/experiments/nonreliance.py notices.csv [--cache FILE]
Prints totals only, no company names.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd
from company_restatements import YEARS, load, prepare, report, score

LONGEST_REGULAR_DAYS = 105  # 90 days for the smallest companies, 15 more after a notice of late filing
BLANK_CHECK = "select cik from iceberg.marts.dim_company where sic = '6770'"


def blank_check_companies() -> set[str]:
    import os

    from trino.dbapi import connect

    cur = connect(host=os.getenv("TRINO_HOST", "127.0.0.1"), port=int(os.getenv("TRINO_PORT", "8080")), user="engineer").cursor()
    cur.execute(BLANK_CHECK)
    return {row[0] for row in cur.fetchall()}


def with_notices(s: pd.DataFrame, notices: pd.DataFrame, filed_again: pd.Series) -> pd.DataFrame:
    s = s.copy()
    s["row"] = range(len(s))
    pairs = s[["row", "cik", "filed"]].merge(notices[["cik", "filed"]].drop_duplicates(), on="cik", suffixes=("", "_notice"))
    gap = (pairs.filed_notice - pairs.filed).dt.days
    s["y"] = s.row.isin(pairs.row[(gap > 0) & (gap <= 730)])
    s["known"] = s.y | filed_again.to_numpy()
    before = pairs[(gap <= 0) & (gap > -5 * 365.25)].groupby("row").size()
    s["earlier_notices"] = s.row.map(before).fillna(0)
    return s.drop(columns="row")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("notices", type=Path)
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    s = prepare(load(args.cache))
    features = [*s.attrs["features"], "earlier_notices"]
    notices = pd.read_csv(args.notices, dtype={"cik": str}, parse_dates=["filed"])
    s = with_notices(s, notices, s.filed_again)
    s = s[~s.cik.isin(blank_check_companies())].reset_index(drop=True)
    s["model"] = score(s, features)
    s["small"], s["late"], s["changes"] = -s.assets_sort, s.days_to_filing.astype(float), s.earlier_changes
    s = s[s.year.isin(YEARS)]
    report(s, {"model": ["model"], "smallest assets": ["small"], "latest filing": ["late"], "earlier changes": ["changes", "small"],
               "earlier notices": ["earlier_notices", "small"]}, "withdrawn")
    notice, late = s.earlier_notices > 0, s.days_to_filing > LONGEST_REGULAR_DAYS
    for name, rows in {"neither sign": ~notice & ~late, "earlier notice": notice, "late": late, "both": notice & late}.items():
        group = s[rows]
        print(f"  {name:<16} {len(group):>7,} reports, outcome unknown {1 - group.known.mean():.1%}, {group.y.sum():>5,} withdrawn later = "
              f"{group.y.sum() / group.known.sum():.1%} of known outcomes, {group.y.mean():.1%} of all")


if __name__ == "__main__":
    main()
