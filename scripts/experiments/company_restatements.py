"""Computes docs/experiments/2026-12-30-company-restatements.md. Needs Trino and the published SEC tables.

Usage: python scripts/experiments/company_restatements.py [--cache FILE]
Prints totals only, no company names.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from ledgerflow.watch.model import ENSEMBLE_SEEDS, _build_classifier

BUDGET = 200
YEARS = range(2016, 2025)
INSTANTS = ("total_assets", "total_liabilities", "total_equity", "current_assets", "current_liabilities", "accounts_receivable",
            "inventory", "goodwill")
FLOWS = ("revenue", "net_income", "operating_cash_flow")
ANNUAL = "duration_days between 350 and 380"
REPORTS = f"""
    select cik, period_start, period_end, min(known_from) as filed
    from iceberg.marts.fct_financial_fact
    where concept = 'NetIncomeLoss' and unit = 'USD' and {ANNUAL} and version_no = 1 and first_form = '10-K'
      and date_diff('day', period_end, known_from) between 0 and 200
    group by 1, 2, 3
"""
QUERIES = {
    "reports": f"""
        with r as ({REPORTS})
        select r.*, cast(f.value as double) as value, d.sic_division
        from r join iceberg.marts.fct_financial_fact f on f.cik = r.cik and f.concept = 'NetIncomeLoss' and f.unit = 'USD'
             and f.period_start = r.period_start and f.period_end = r.period_end and f.version_no = 1
        left join iceberg.marts.dim_company d on d.cik = r.cik""",
    "changes": f"""
        select f.cik, f.period_start, f.period_end, f.version_no, f.known_from, f.first_form, cast(f.value as double) as value
        from iceberg.marts.fct_financial_fact f
        where f.concept = 'NetIncomeLoss' and f.unit = 'USD' and {ANNUAL}""",
    # fct_financial_fact names only the first filing of a value, so a change first shown in a 10-Q would be missed there
    "ten_k_values": """
        select distinct cik, period_start, period_end, filed as known_from, cast(value as double) as value
        from iceberg.silver.sec_facts
        where concept = 'NetIncomeLoss' and taxonomy = 'us-gaap' and unit = 'USD' and duration_days between 350 and 380
          and form in ('10-K', '10-K/A')""",
    "annual_filings": """
        select distinct cik, known_from from iceberg.marts.fct_financial_fact where first_form = '10-K' and taxonomy = 'us-gaap'""",
    "first_seen": "select cik, min(known_from) as first_seen from iceberg.marts.fct_financial_fact group by 1",
    "figures": f"""
        with r as ({REPORTS})
        select r.cik, r.period_end, r.filed, f.metric, date_diff('day', f.period_end, r.period_end) > 100 as year_before,
               min_by(cast(f.value as double), (f.priority, f.concept)) as value
        from r join iceberg.marts.fct_financial_fact f on f.cik = r.cik and f.unit = 'USD'
             and f.known_from <= r.filed and (f.known_to is null or f.known_to > r.filed)
             and (f.period_end = r.period_end or date_diff('day', f.period_end, r.period_end) between 350 and 380)
        where (f.metric in ({", ".join(f"'{m}'" for m in INSTANTS)}) and f.duration_days is null)
           or (f.metric in ({", ".join(f"'{m}'" for m in FLOWS)}) and f.{ANNUAL})
        group by 1, 2, 3, 4, 5""",
}


def load(cache: Path | None) -> dict[str, pd.DataFrame]:
    if cache and cache.exists():
        return pd.read_pickle(cache)
    import os

    from trino.dbapi import connect

    def run(sql: str) -> pd.DataFrame:
        cur = connect(host=os.getenv("TRINO_HOST", "127.0.0.1"), port=int(os.getenv("TRINO_PORT", "8080")), user="engineer").cursor()
        cur.execute(sql)
        rows = cur.fetchall()
        return pd.DataFrame(rows, columns=[c[0] for c in cur.description])

    out = {name: run(sql) for name, sql in QUERIES.items()}
    if cache:
        pd.to_pickle(out, cache)
    return out


def looks_like_typing(old: np.ndarray, new: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = np.abs(new / old)
    turned = np.isclose(new, -old, rtol=1e-9) & (old != 0)
    scale = np.zeros(len(old), dtype=bool)
    for factor in (1e3, 1e6, 1e-3, 1e-6):
        scale |= np.abs(ratio / factor - 1) <= 0.01
    return turned | scale


def prepare(d: dict[str, pd.DataFrame]) -> pd.DataFrame:
    d = {k: v.copy() for k, v in d.items()}
    for frame in d.values():
        for c in ("period_start", "period_end", "filed", "known_from", "first_seen"):
            if c in frame:
                frame[c] = pd.to_datetime(frame[c])
    r = d["reports"].drop_duplicates(["cik", "period_start", "period_end"]).sort_values(["cik", "period_end", "filed"])
    r = r.drop_duplicates(["cik", "period_end"]).reset_index(drop=True)
    window = pd.Timedelta(days=730)
    key = ["cik", "period_start", "period_end"]

    later = d["ten_k_values"].merge(r[[*key, "filed", "value"]], on=key, suffixes=("", "_first"))
    later = later[(later.known_from > later.filed) & (later.known_from <= later.filed + window)]
    big = (later.value - later.value_first).abs() >= 0.05 * later.value_first.abs()
    big &= later.value != later.value_first
    typing = looks_like_typing(later.value_first.to_numpy(), later.value.to_numpy())
    print(f"later changes of 5% or more: {big.sum():,}, of which look like typing errors: {(big & typing).sum():,}")
    changed = later[big & ~typing][key].drop_duplicates().assign(y=True)
    r = r.merge(changed, on=key, how="left")
    r["y"] = r.y.eq(True)

    filings = d["annual_filings"].merge(r[["cik", "period_end", "filed"]], on="cik")
    filings = filings[(filings.known_from > filings.filed) & (filings.known_from <= filings.filed + window)]
    r = r.merge(filings[["cik", "period_end"]].drop_duplicates().assign(filed_again=True), on=["cik", "period_end"], how="left")
    r["filed_again"] = r.filed_again.eq(True)
    r["known"] = r.y | r.filed_again

    # earlier changes to annual profit that were public on the filing day
    versions = d["changes"].sort_values([*key, "version_no"])
    versions["before"] = versions.groupby(key).value.shift()
    moved = versions[(versions.version_no > 1) & ((versions.value - versions.before).abs() >= 0.05 * versions.before.abs())]
    moved = moved[["cik", "known_from"]].merge(r[["cik", "period_end", "filed"]], on="cik")
    counts = moved[moved.known_from <= moved.filed].groupby(["cik", "period_end"]).size().rename("earlier_changes")
    r = r.merge(counts, on=["cik", "period_end"], how="left").merge(d["first_seen"], on="cik", how="left")
    r["earlier_changes"] = r.earlier_changes.fillna(0)

    f = d["figures"]
    f["name"] = np.where(f.year_before.astype(bool), "prior_", "") + f.metric
    wide = f.pivot_table(index=["cik", "period_end"], columns="name", values="value", aggfunc="first").reset_index()
    r = r.merge(wide, on=["cik", "period_end"], how="left", validate="one_to_one")
    a = r.total_assets.where(r.total_assets > 0)
    x = pd.DataFrame(index=r.index)
    x["size"] = np.log10(a)
    x["sales_size"] = np.log10(r.revenue.where(r.revenue > 0))
    x["profit"], x["cash_flow"] = r.net_income / a, r.operating_cash_flow / a
    x["accruals"] = (r.net_income - r.operating_cash_flow) / a
    x["debt"], x["negative_equity"] = r.total_liabilities / a, (r.total_equity < 0).astype(float).where(r.total_equity.notna())
    x["current_ratio"] = r.current_assets / r.current_liabilities.where(r.current_liabilities > 0)
    for m in ("accounts_receivable", "inventory", "goodwill"):
        x[f"{m}_share"] = r[m] / a
    for m in ("revenue", "total_assets", "accounts_receivable", "inventory"):
        x[f"{m}_change"] = r[m] / r[f"prior_{m}"].where(r[f"prior_{m}"] > 0) - 1
    x["loss"] = (r.net_income < 0).astype(float).where(r.net_income.notna())
    x["loss_before"] = (r.prior_net_income < 0).astype(float).where(r.prior_net_income.notna())
    x["days_to_filing"] = (r.filed - r.period_end).dt.days
    x["years_seen"] = (r.filed - r.first_seen).dt.days / 365.25
    x["earlier_changes"] = r.earlier_changes
    x["missing"] = r[[*INSTANTS, *FLOWS]].isna().sum(axis=1)
    x["industry"] = r.sic_division.astype("category").cat.codes.astype(float).where(r.sic_division.notna())
    r["year"] = r.filed.dt.year
    r["assets_sort"] = r.total_assets.fillna(np.inf)
    out = pd.concat([r[["cik", "period_end", "filed", "year", "y", "known", "filed_again", "assets_sort"]], x.replace([np.inf, -np.inf], np.nan)], axis=1)
    out.attrs["features"] = list(x.columns)
    return out.sort_values(["filed", "cik", "period_end"]).reset_index(drop=True)


def score(s: pd.DataFrame, features: list[str]) -> np.ndarray:
    x, y = s[features].to_numpy(dtype=np.float32), s.y.to_numpy()
    closed = s.filed + pd.Timedelta(days=730)
    out = np.full(len(s), np.nan)

    def fit(year: int) -> tuple[np.ndarray, np.ndarray]:
        train = (s.known & (closed < pd.Timestamp(year, 1, 1))).to_numpy()
        rows = np.flatnonzero((s.year == year).to_numpy())
        p = [_build_classifier(seed).fit(x[train], y[train]).predict_proba(x[rows])[:, 1] for seed in ENSEMBLE_SEEDS]
        return rows, np.mean(p, axis=0)

    with ThreadPoolExecutor(2) as pool:
        for rows, p in pool.map(fit, YEARS):
            out[rows] = p
    return out


def report(s: pd.DataFrame, methods: dict[str, list[str]], word: str) -> None:
    """Prints the lists of every method against the outcome `y`, and the three marks shared by both tests."""
    hits, listed = {}, {}
    for name, columns in methods.items():
        order = s.sort_values(["year", *columns, "cik"], ascending=[True, *([False] * len(columns)), True], na_position="last")
        top = order.groupby("year").head(BUDGET)
        hits[name] = top[top.known].groupby("year").y.sum().reindex(YEARS, fill_value=0)
        listed[name] = (int(top.known.sum()), len(top))
    known = s[s.known]
    print(f"{len(s):,} reports, outcome unknown {1 - len(known) / len(s):.1%}, {word} later {known.y.sum():,} ({known.y.mean():.2%})")
    print(pd.DataFrame({**hits, word: known.groupby("year").y.sum(), "reports": known.groupby("year").size()}).to_string())
    for name in methods:
        print(f"  {name:<16} {hits[name].sum():>4} {word} of {listed[name][0]:,} listings with a known outcome = "
              f"{hits[name].sum() / listed[name][0]:.1%} (all listings {listed[name][1]:,})")
    simple = [m for m in methods if m != "model"]
    best = max(simple, key=lambda m: hits[m].sum())
    marks = {
        f"1. at least 25% more than the best single figure ({best})": hits["model"].sum() >= 1.25 * hits[best].sum(),
        f"2. at least 15% of listings {word} later": hits["model"].sum() / listed["model"][0] >= 0.15,
        "3. more than the best single figure in at least 7 of 9 years": int((hits["model"] > hits[best]).sum()) >= 7,
    }
    for text, ok in marks.items():
        print(f"{'pass' if ok else 'FAIL'}  {text}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path)
    s = prepare(load(parser.parse_args().cache))
    s["model"] = score(s, s.attrs["features"])
    s["small"], s["late"], s["changes"] = -s.assets_sort, s.days_to_filing.astype(float), s.earlier_changes
    s = s[s.year.isin(YEARS)]
    methods = {"model": ["model"], "smallest assets": ["small"], "latest filing": ["late"], "earlier changes": ["changes", "small"]}
    report(s, methods, "changed")

if __name__ == "__main__":
    main()
