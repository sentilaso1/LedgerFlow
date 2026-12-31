"""Construction and property loans in the watchlist model: docs/experiments/2027-01-01-construction-loans.md.

Usage: python scripts/experiments/construction_loans.py --reports DIR --cache DIR
DIR for reports holds one file per quarter (YYYYMMDD.csv) with CERT, EQTOT, LNATRES, LNRECONS, LNREMULT, LNRENRES from the public FDIC API.
Prints totals and names of failed banks only.
"""

from __future__ import annotations

import argparse
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "5")

import numpy as np
import pandas as pd
from county_exposure import query
from local_economy import banks_caught, train_and_score
from sklearn.metrics import average_precision_score

from ledgerflow.watch import store
from ledgerflow.watch.model import FEATURES

NEW = ["construction", "property"]
NAMED = {32633: "Washington Mutual", 29730: "IndyMac", 13693: "Corus Bank", 32247: "BankUnited", 9609: "Colonial Bank"}


def loan_figures(folder: Path) -> pd.DataFrame:
    parts = []
    for file in sorted(folder.glob("????????.csv")):
        r = pd.read_csv(file)
        capital = (r.EQTOT + r.LNATRES).where(lambda c: c > 0)
        parts.append(pd.DataFrame({"cert": r.CERT.astype(int), "report": pd.Timestamp(file.stem), "construction": r.LNRECONS / capital,
                                   "property": (r.LNRECONS + r.LNREMULT + r.LNRENRES) / capital}))
    return pd.concat(parts, ignore_index=True)


def exchange(d: pd.DataFrame, seed: int) -> pd.DataFrame:
    """Every bank gets both figures of another bank of the same list date."""
    rng = np.random.default_rng(seed)
    out = d.copy()
    values = d[NEW].to_numpy(copy=True)
    for rows in d.groupby("as_of_date").indices.values():
        values[rows] = values[rng.permutation(rows)]
    out[NEW] = values
    return out


def load(reports: Path, cache: Path) -> pd.DataFrame:
    file = cache / "construction_loans.pkl"
    if file.exists():
        return pd.read_pickle(file)
    d = store.load_published_inputs().frame[["cert", "as_of_date", "feature_report_date", "failed_within_12m", "label_faildate", *FEATURES]].copy()
    d["cert"] = d.cert.astype(int)
    for column in ("as_of_date", "feature_report_date", "label_faildate"):
        d[column] = pd.to_datetime(d[column])
    d["failed_within_12m"] = d.failed_within_12m.fillna(False).astype(bool)
    d = d.merge(loan_figures(reports), left_on=["cert", "feature_report_date"], right_on=["cert", "report"], how="left", validate="one_to_one", indicator=True)
    print(f"{len(d):,} bank-quarters, {(d._merge == 'both').mean():.2%} with a loan report")
    missing = set(d.feature_report_date[d._merge != "both"]) - set(d.feature_report_date[d._merge == "both"])
    if missing:
        raise RuntimeError(f"no loan file for {sorted(missing)[:5]}")
    d = d.drop(columns=["_merge", "report"]).sort_values(["as_of_date", "cert"], kind="mergesort").reset_index(drop=True)
    d.to_pickle(file)
    return d


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--cache", type=Path, required=True)
    args = parser.parse_args()
    d = load(args.reports, args.cache)
    print("filled in: " + ", ".join(f"{c} {d[c].notna().mean():.1%}, median {d[c].median():.2f}" for c in NEW))

    base, more = list(FEATURES), [*FEATURES, *NEW]
    frames = [("today", d, base), ("with loans", d, more), *((f"exchanged {s}", exchange(d, s), more) for s in (1, 2, 3))]
    work = [(name, f[["as_of_date", "failed_within_12m", *columns]], columns, None) for name, f, columns in frames]
    with ProcessPoolExecutor(max_workers=4) as pool:
        scores = {name: s for name, s, _ in pool.map(train_and_score, work)}
    pd.to_pickle({"rows": d[["cert", "as_of_date"]], **scores}, args.cache / "construction_scores.pkl")

    published = query("select cert, cast(as_of_date as varchar) as day, score from iceberg.ds.bank_watch_scores where year(as_of_date) between 2001 and 2025")
    published["as_of_date"] = pd.to_datetime(published.day)
    published["cert"] = published.cert.astype(int)
    same = d.assign(mine=scores["today"])[["cert", "as_of_date", "mine"]].merge(published, on=["cert", "as_of_date"])
    print(f"check: today's scores rebuilt, {len(same):,} rows, largest difference {np.abs(same.mine - same.score.astype(float)).max():.1e}")

    fails = query("select cert, min(faildate) as faildate from iceberg.marts.fct_bank_failure where restype = 'FAILURE' and cert is not null and faildate >= date '2007-12-30' group by cert")
    fails = pd.to_datetime(fails.set_index(fails.cert.astype(int)).faildate)
    crisis = set(fails[fails <= pd.Timestamp("2010-12-31")].index)
    recent = d.as_of_date.dt.year.between(2014, 2025)
    table = {}
    for name, score in scores.items():
        row = {p: banks_caught(d, score, *p)[0] for p in ((2001, 2006), (2007, 2013), (2014, 2025))}
        for day in ("2007-12-29", "2006-12-29"):
            on = d.as_of_date == day
            top = d.cert[on].iloc[np.argsort(-score[on], kind="stable")[: int(np.ceil(on.sum() / 10))]]
            row[f"tenth {day[:4]}"] = len(crisis & set(top))
        row["average precision 2014 on"] = round(average_precision_score(d.failed_within_12m[recent], score[recent]), 4)
        table[name] = row
    print(pd.DataFrame(table).T.to_string())
    print("failed banks: " + ", ".join(f"{p[0]}-{p[1]} {banks_caught(d, scores['today'], *p)[1]}" for p in ((2001, 2006), (2007, 2013), (2014, 2025))) + f"; crisis {len(crisis)}")

    for name in ("today", "with loans"):
        rank = pd.Series(scores[name], index=d.index).groupby(d.as_of_date).rank(ascending=False, method="first")
        for cert, bank in NAMED.items():
            rows = (d.cert == cert) & (d.as_of_date < fails[cert]) & (d.as_of_date > fails[cert] - pd.Timedelta(days=730))
            print(f"  {name}: {bank}, rank on the last lists before {fails[cert].date()}: " + ", ".join(str(int(r)) for r in rank[rows].tail(8)))

    now, new = table["today"], table["with loans"]
    chance = np.mean([table[f"exchanged {s}"][(2007, 2013)] for s in (1, 2, 3)])
    ap = "average precision 2014 on"
    print(f"1. {new[(2007, 2013)]}, needed 275: {new[(2007, 2013)] >= 275}")
    print(f"2. {new[(2014, 2025)]}, needed 43: {new[(2014, 2025)] >= 43}")
    print(f"3. {new['tenth 2007']}, needed 163: {new['tenth 2007'] >= 163}")
    print(f"4. exchanged {chance:.1f}, gain {new[(2007, 2013)] - chance:.1f}, needed 20: {new[(2007, 2013)] - chance >= 20}")
    print(f"5. {new[ap]} against {now[ap]}, needed {0.95 * now[ap]:.4f}: {new[ap] >= 0.95 * now[ap]}")


if __name__ == "__main__":
    main()
