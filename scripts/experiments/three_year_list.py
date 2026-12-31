"""A list for failures two and three years ahead: docs/experiments/2027-01-01-three-year-list.md.

Usage: python scripts/experiments/three_year_list.py --cache DIR   (run construction_loans.py with the same --cache first)
Prints totals and names of failed banks only.
"""

from __future__ import annotations

import argparse
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "6")

import numpy as np
import pandas as pd
from construction_loans import NEW
from county_exposure import query

from ledgerflow.watch.model import (
    ENSEMBLE_SEEDS,
    FEATURES,
    NEGATIVE_SAMPLE_FRACTION,
    NEGATIVE_SAMPLE_WEIGHT,
    _build_classifier,
)

NEAR, FAR = 365, 1096
YEARS = range(2001, 2023)
CRISIS = range(2005, 2010)
PLACES = 100
NAMED = {32633: "Washington Mutual", 29730: "IndyMac", 30968: "Downey Savings", 32247: "BankUnited", 13693: "Corus Bank", 9609: "Colonial Bank", 35469: "Integrity Bank"}


def train_and_score(job: tuple[pd.DataFrame, list[str]]) -> np.ndarray:
    """Scores of the December lists; every model learns only from list dates whose three years had ended."""
    d, columns = job
    x = d[columns].to_numpy(np.float32)
    late = d.days.between(NEAR + 1, FAR).to_numpy()
    soon = d.days.between(0, NEAR).to_numpy()
    end = d.as_of_date + pd.Timedelta(days=FAR)
    year = d.as_of_date.dt.year.to_numpy()
    december = d.as_of_date.dt.month.to_numpy() == 12
    scores = np.full(len(d), np.nan)
    keep = [late | (np.random.default_rng(s).random(len(d)) < NEGATIVE_SAMPLE_FRACTION) for s in ENSEMBLE_SEEDS]
    weight = np.where(late, 1.0, NEGATIVE_SAMPLE_WEIGHT)
    for y in YEARS:
        closed = (end < pd.Timestamp(y, 1, 1)).to_numpy() & ~soon
        now = december & (year == y)
        total = np.zeros(now.sum())
        for seed, sample in zip(ENSEMBLE_SEEDS, keep, strict=True):
            rows = closed & sample
            total += _build_classifier(seed).fit(x[rows], late[rows].astype(int), sample_weight=weight[rows]).predict_proba(x[now])[:, 1]
        scores[now] = total / len(ENSEMBLE_SEEDS)
    return scores


def hits(d: pd.DataFrame, order: pd.Series) -> tuple[pd.Series, set[int]]:
    """Failures between day 366 and day 1096 among the first 100 of each December list; `order` is highest first."""
    lists = d.assign(order=order)[(d.as_of_date.dt.month == 12) & d.as_of_date.dt.year.isin(YEARS)]
    top = lists.sort_values(["as_of_date", "order", "cert"], ascending=[True, False, True]).groupby("as_of_date").head(PLACES)
    late = top[top.days.between(NEAR + 1, FAR)]
    return late.groupby(late.as_of_date.dt.year).size().reindex(YEARS, fill_value=0), set(late.cert)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, required=True)
    cache = parser.parse_args().cache
    d = pd.read_pickle(cache / "construction_loans.pkl")
    year_ahead = pd.read_pickle(cache / "construction_scores.pkl")
    if not (year_ahead["rows"].cert.to_numpy() == d.cert.to_numpy()).all():
        raise RuntimeError("scores and rows do not fit together")
    fails = query("select cert, min(faildate) as faildate from iceberg.marts.fct_bank_failure where restype = 'FAILURE' and cert is not null group by cert")
    d["fail"] = d.cert.map(pd.to_datetime(fails.set_index(fails.cert.astype(int)).faildate))
    d["days"] = (d.fail - d.as_of_date).dt.days

    more = [*FEATURES, *NEW]
    work = [(d[["as_of_date", "days", *more]], more), (d[["as_of_date", "days", *FEATURES]], list(FEATURES))]
    with ProcessPoolExecutor(max_workers=2) as pool:
        three, three_without = pool.map(train_and_score, work)
    pd.to_pickle({"rows": d[["cert", "as_of_date"]], "three years": three, "three years, 20 figures": three_without}, cache / "three_year_scores.pkl")

    orders = {
        "three years": pd.Series(three, d.index),
        "three years, 20 figures": pd.Series(three_without, d.index),
        "12 months, 22 figures": pd.Series(year_ahead["with loans"], d.index),
        "watchlist score": pd.Series(year_ahead["today"], d.index),
        "construction loans": d.construction,
    }
    counted = {name: hits(d, order) for name, order in orders.items()}
    table = pd.DataFrame({name: c for name, (c, _) in counted.items()})
    print(table.to_string())
    for name, (count, certs) in counted.items():
        crisis = count[list(CRISIS)].sum()
        print(f"{name:26} crisis {crisis:4}  other {count.sum() - crisis:4}  all {count.sum():4} of {PLACES * len(YEARS)} ({count.sum() / PLACES / len(YEARS):.1%}), {len(certs)} different banks")

    rank = orders["three years"].groupby(d.as_of_date).rank(ascending=False, method="first")
    for cert, name in NAMED.items():
        rows = (d.cert == cert) & rank.notna() & d.days.between(1, FAR)
        print(f"  {name}: rank in " + ", ".join(f"{t.year} {int(r)}" for t, r in zip(d.as_of_date[rows], rank[rows], strict=True)))

    new, crisis = table["three years"].sum(), table.loc[list(CRISIS), "three years"].sum()
    old = table["12 months, 22 figures"].sum()
    print(f"1. {new}, needed 220: {new >= 220}")
    print(f"2. {crisis}, needed 125: {crisis >= 125}")
    print(f"3. {new - crisis}, needed 73: {new - crisis >= 73}")
    print(f"4. {new} against {old}, needed {1.2 * old:.1f}: {new >= 1.2 * old}")


if __name__ == "__main__":
    main()
