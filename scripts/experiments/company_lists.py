"""Seals and later checks the company lists of docs/experiments/2027-01-01-company-lists-sealed.md.

Usage: python scripts/experiments/company_lists.py seal  --cache FILE   (writes the private lists once, prints their fingerprints)
       python scripts/experiments/company_lists.py early --cache FILE   (counts the outcomes up to 2026-12-28)
Prints totals only, no company names.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

import company_restatements as base
import numpy as np
import pandas as pd

FOLDER = Path("reports/companies/sealed")
SEALED_YEARS = (2025, 2026)
METHODS = {"model": ["model"], "smallest assets": ["small"], "latest filing": ["late"], "earlier changes": ["changes", "small"]}


def scored(cache: Path, years: range) -> tuple[pd.DataFrame, dict[str, pd.DataFrame]]:
    data = base.load(cache)
    s = base.prepare(data)
    base.YEARS = years
    s["model"] = base.score(s, s.attrs["features"])
    s["small"], s["late"], s["changes"] = -s.assets_sort, s.days_to_filing.astype(float), s.earlier_changes
    return s[s.year.isin(years)].copy(), data


def lists(s: pd.DataFrame) -> pd.DataFrame:
    """The first 200 reports of every filing year in every order, ties to the lower company number as in the first test."""
    parts = []
    for method, columns in METHODS.items():
        order = s.sort_values(["year", *columns, "cik"], ascending=[True, *([False] * len(columns)), True], na_position="last")
        top = order.groupby("year").head(base.BUDGET)
        parts.append(top[["year", "cik", "period_end", "filed", "model"]].assign(method=method, place=top.groupby("year").cumcount() + 1))
    return pd.concat(parts, ignore_index=True)


def seal(cache: Path) -> None:
    s, data = scored(cache, range(SEALED_YEARS[0], SEALED_YEARS[1] + 1))
    from trino.dbapi import connect

    cur = connect(host="127.0.0.1", port=8080, user="engineer").cursor()
    cur.execute("select cik, name from iceberg.marts.dim_company")
    names = dict(cur.fetchall())
    FOLDER.mkdir(parents=True, exist_ok=True)
    for year, top in lists(s).groupby("year"):
        file = FOLDER / f"profit_changes_filed_{year}.csv"
        if file.exists():
            raise SystemExit(f"{file} exists; a sealed list is never written again")
        top = top.assign(name=top.cik.map(names), score=top.model.map("{:.6f}".format))
        for column in ("period_end", "filed"):
            top[column] = top[column].dt.date
        top[["method", "place", "cik", "name", "period_end", "filed", "score"]].to_csv(file, index=False, lineterminator="\n")
        reports = s[s.year == year]
        print(f"{year}: {len(reports):,} reports filed up to {reports.filed.max().date()}, {len(top)} rows, sha256 {hashlib.sha256(file.read_bytes()).hexdigest()}")


def early(cache: Path) -> None:
    s, data = scored(cache, base.YEARS)
    old = lists(s)
    new = pd.read_csv(FOLDER / "profit_changes_filed_2025.csv", dtype={"cik": str}, parse_dates=["period_end", "filed"]).assign(year=2025)
    listed = pd.concat([old, new[["year", "cik", "period_end", "filed", "method", "place"]]], ignore_index=True)

    key = ["cik", "period_start", "period_end"]
    r = data["reports"].copy()
    later = data["ten_k_values"].copy()
    for frame in (r, later):
        for column in ("period_start", "period_end", "filed", "known_from"):
            if column in frame:
                frame[column] = pd.to_datetime(frame[column])
    r = r.sort_values(["cik", "period_end", "filed"]).drop_duplicates(["cik", "period_end"])
    later = later.merge(r[[*key, "filed", "value"]], on=key, suffixes=("", "_first"))
    limit = pd.to_datetime(dict(year=later.filed.dt.year + 1, month=12, day=28))
    later = later[(later.known_from > later.filed) & (later.known_from <= later.filed + pd.Timedelta(days=730)) & (later.known_from <= limit)]
    big = ((later.value - later.value_first).abs() >= 0.05 * later.value_first.abs()) & (later.value != later.value_first)
    typing = base.looks_like_typing(later.value_first.to_numpy(), later.value.to_numpy())
    changed = later[big & ~typing][["cik", "period_end"]].drop_duplicates().assign(hit=True)
    listed = listed.merge(changed, on=["cik", "period_end"], how="left")
    listed["hit"] = listed.hit.eq(True)
    table = listed.pivot_table(index="year", columns="method", values="hit", aggfunc="sum")[list(METHODS)].astype(int)
    print(table.to_string())
    before, now = table.loc[2016:2024, "model"].mean(), table.loc[2025, "model"]
    best = table.loc[2025, [m for m in METHODS if m != "model"]].max()
    print(f"at this point the lists of 2016 to 2024 held {before:.1f} on average (lowest {table.loc[2016:2024, 'model'].min()}); 2025 holds {now}, needed {0.75 * before:.1f}: {now >= 0.75 * before}")
    print(f"best simple order of 2025: {best}, needed {1.25 * best:.2f}: {now >= 1.25 * best}")
    all_2025 = r[r.filed.dt.year == 2025].merge(changed, on=["cik", "period_end"], how="left")
    print(f"all reports filed in 2025: {len(all_2025):,}, changed so far {np.mean(all_2025.hit.eq(True)):.2%}; on the list {now / base.BUDGET:.1%}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("step", choices=["seal", "early"])
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    (seal if args.step == "seal" else early)(args.cache)


if __name__ == "__main__":
    main()
