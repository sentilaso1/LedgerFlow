"""House prices and unemployment in the watchlist model: docs/experiments/2026-12-31-local-economy.md.

Usage: python scripts/experiments/local_economy.py --cache DIR
Downloads public FHFA and FRED/ALFRED files into DIR once. Prints totals only, no bank is named.
"""

from __future__ import annotations

import argparse
import io
import os
import subprocess
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

os.environ.setdefault("OMP_NUM_THREADS", "5")

import numpy as np
import pandas as pd
from county_exposure import HIT_SHARE, TOP, YEAR_DAYS, query

from ledgerflow.watch.model import (
    ENSEMBLE_SEEDS,
    FEATURES,
    NEGATIVE_SAMPLE_FRACTION,
    NEGATIVE_SAMPLE_WEIGHT,
    _build_classifier,
)

STATES = ("AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT "
          "VT VA WA WV WI WY").split()
LOCAL = ("house_1y", "house_5y", "unemployment", "unemployment_1y")
CHECK_YEARS = range(2008, 2013)
FHFA = "https://www.fhfa.gov/hpi/download/quarterly_datasets/"
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv?id="
ALFRED = "https://alfred.stlouisfed.org/graph/alfredgraph.csv?id="


def fetch(cache: Path, name: str, url: str) -> str:
    file = cache / name
    if not file.exists():
        # curl, because the Fed's server does not answer Python's client; its robots.txt allows these files with one second between calls
        part = file.with_suffix(".part")
        subprocess.run(["curl", "-sSfL", "--retry", "3", "-m", "60", "-o", str(part), url], check=True)
        part.replace(file)
        time.sleep(1)
    return file.read_text(encoding="utf-8")


def fed_series(cache: Path, suffix: str, vintage: str | None = None) -> pd.DataFrame:
    """One column per state, index = first day of the period."""
    parts = []
    for i in range(0, len(STATES), 10):
        block = STATES[i : i + 10]
        ids = ",".join(s + suffix for s in block)
        url = f"{ALFRED}{ids}&vintage_date={','.join([vintage] * len(block))}" if vintage else FRED + ids
        frame = pd.read_csv(io.StringIO(fetch(cache, f"{suffix}_{vintage or 'now'}_{i}.csv", url)), index_col=0, parse_dates=True, na_values=".")
        frame.columns = [c[:2] for c in frame.columns]
        parts.append(frame)
    return pd.concat(parts, axis=1)[STATES].astype(float)


def by_quarter(monthly_or_quarterly: pd.DataFrame) -> pd.DataFrame:
    """Value of the last month of each quarter; index = quarter number (year * 4 + quarter - 1)."""
    index = monthly_or_quarterly.index
    last = index.month % 3 == 0 if len(set(index.month)) == 12 else np.ones(len(index), dtype=bool)
    out = monthly_or_quarterly[last]
    out.index = out.index.year * 4 + (out.index.month - 1) // 3
    return out


def changes(house: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    full = house.reindex(range(house.index.min(), house.index.max() + 1))
    return 100 * (full / full.shift(4) - 1), 100 * (full / full.shift(20) - 1)


def lookup(table: pd.DataFrame, quarter: pd.Series, place: pd.Series) -> np.ndarray:
    return table.stack().reindex(pd.MultiIndex.from_arrays([quarter, place])).to_numpy()


def local_figures(d: pd.DataFrame, metro: pd.DataFrame, state: pd.DataFrame, jobs: pd.DataFrame, seed: int | None) -> pd.DataFrame:
    """The four figures per row of `d`; with a seed, every place gets the figures of another place."""
    if seed is not None:
        rng = np.random.default_rng(seed)
        order = rng.permutation(len(STATES))
        state = pd.DataFrame(state[STATES].to_numpy()[:, order], index=state.index, columns=STATES)
        jobs = pd.DataFrame(jobs[STATES].to_numpy()[:, order], index=jobs.index, columns=STATES)
        metro = pd.DataFrame(metro.to_numpy()[:, rng.permutation(metro.shape[1])], index=metro.index, columns=metro.columns)
    out = pd.DataFrame(index=d.index)
    in_metro = ~np.isnan(lookup(metro, d.q, d.metro))
    for name, m, s in zip(LOCAL[:2], changes(metro), changes(state), strict=True):
        out[name] = np.where(in_metro, lookup(m, d.q, d.metro), lookup(s, d.q, d.stalp))
    out["unemployment"] = lookup(jobs, d.q, d.stalp)
    out["unemployment_1y"] = lookup(jobs - jobs.shift(4), d.q, d.stalp)
    return out


def train_and_score(job: tuple[str, pd.DataFrame, list[str], pd.DataFrame | None]) -> tuple[str, np.ndarray, np.ndarray | None]:
    """Same procedure as ledgerflow.watch.model.score_walk_forward; `other` holds rows to score with other local figures."""
    name, d, columns, other = job
    y = d.failed_within_12m.to_numpy()
    x = d[columns].to_numpy(np.float32)
    x_other = other[columns].to_numpy(np.float32) if other is not None else None
    years = d.as_of_date.dt.year.to_numpy()
    end = d.as_of_date + YEAR_DAYS
    keep = [y | (np.random.default_rng(s).random(len(d)) < NEGATIVE_SAMPLE_FRACTION) for s in ENSEMBLE_SEEDS]
    weight = np.where(y, 1.0, NEGATIVE_SAMPLE_WEIGHT)
    scores, scores_other = np.zeros(len(d)), np.zeros(len(other)) if other is not None else None
    for year in range(2001, 2026):
        closed = (end < pd.Timestamp(year, 1, 1)).to_numpy()
        for seed, sample in zip(ENSEMBLE_SEEDS, keep, strict=True):
            rows = closed & sample
            model = _build_classifier(seed).fit(x[rows], y[rows].astype(int), sample_weight=weight[rows])
            now = years == year
            scores[now] += model.predict_proba(x[now])[:, 1] / len(ENSEMBLE_SEEDS)
            if other is not None and year in CHECK_YEARS:
                now = other.as_of_date.dt.year.to_numpy() == year
                scores_other[now] += model.predict_proba(x_other[now])[:, 1] / len(ENSEMBLE_SEEDS)
    return name, scores, scores_other


def counties_found(d: pd.DataFrame, score: np.ndarray, held: pd.DataFrame, fails: pd.DataFrame) -> pd.DataFrame:
    rows = []
    december = d.as_of_date.dt.month == 12
    table = d.loc[december, ["cert", "as_of_date"]].assign(chance=score[december])
    for as_of in sorted(table.as_of_date.unique()):
        as_of = pd.Timestamp(as_of)
        if not 2001 <= as_of.year <= 2024:
            continue
        june = held[held.year == as_of.year]
        window = fails[(fails.faildate > as_of) & (fails.faildate <= as_of + YEAR_DAYS)]
        lost = june[june.cert.isin(window.cert)].groupby("county").share.sum()
        hit = set(lost[lost >= HIT_SHARE].index)
        merged = june.merge(table[table.as_of_date == as_of], on="cert")
        risk = (merged.share * merged.chance).groupby(merged.county).sum()
        risk = risk[risk > 0].reset_index(name="risk").sort_values(["risk", "county"], ascending=[False, True]).head(TOP)
        rows.append({"year": as_of.year, "possible": min(TOP, len(hit)), "found": len(hit & set(risk.county))})
    return pd.DataFrame(rows).set_index("year")


def banks_caught(d: pd.DataFrame, score: np.ndarray, first: int, last: int) -> tuple[int, int]:
    """Failed banks on a list of 25 in at least one quarter of their last 12 months; periods by the year of the list, as in the backtest."""
    rows = d.assign(score=score)[d.as_of_date.dt.year.between(first, last)]
    order = rows.sort_values(["as_of_date", "score", "cert"], ascending=[True, False, True])
    listed = order[order.groupby("as_of_date").cumcount() < 25]
    return listed[listed.failed_within_12m].cert.nunique(), rows[rows.failed_within_12m].cert.nunique()


def load(cache: Path) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    file = cache / "local_economy.pkl"
    if file.exists():
        return pd.read_pickle(file)
    from ledgerflow.watch import store

    d = store.load_published_inputs().frame[["cert", "as_of_date", "failed_within_12m", "label_faildate", *FEATURES]].copy()
    more = query("""select f.cert, f.as_of_date, f.feature_report_date, f.stalp, i.cbsa_no, i.cbsa_div_no
                    from iceberg.ds.bank_failure_features f
                    left join iceberg.bronze.fdic_institutions i on try_cast(i.cert as integer) = f.cert""")
    for frame in (d, more):
        frame["as_of_date"] = pd.to_datetime(frame.as_of_date)
        frame["cert"] = frame.cert.astype(int)
    d = d.merge(more, on=["cert", "as_of_date"], how="left", validate="one_to_one")
    d["failed_within_12m"] = d.failed_within_12m.fillna(False).astype(bool)
    d["label_faildate"] = pd.to_datetime(d.label_faildate)
    report = pd.to_datetime(d.feature_report_date)
    d["q"] = report.dt.year * 4 + report.dt.quarter - 1
    d = d.sort_values(["as_of_date", "cert"], kind="mergesort").reset_index(drop=True)
    held = query("""select cast(year as integer) as year, cast(stcntybr as integer) as county, cast(cert as integer) as cert, sum(cast(depsumbr as double)) as dep
                    from iceberg.bronze.fdic_branches group by 1, 2, 3""")
    total = held.groupby(["year", "county"]).dep.transform("sum")
    held = held[total > 0].assign(share=lambda h: h.dep / total[total > 0])
    fails = query("""select cert, min(faildate) as faildate from iceberg.marts.fct_bank_failure
                     where restype = 'FAILURE' and cert is not null and faildate >= date '1994-07-01' group by cert""")
    fails["faildate"] = pd.to_datetime(fails.faildate)
    pd.to_pickle((d, held, fails), file)
    return d, held, fails


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, required=True)
    cache = parser.parse_args().cache
    cache.mkdir(parents=True, exist_ok=True)

    metro = pd.read_csv(io.StringIO(fetch(cache, "metro.csv", FHFA + "hpi_at_metro.csv")), header=None, names=["name", "code", "year", "quarter", "index", "error"],
                        na_values="-", skipinitialspace=True)
    metro["q"] = metro.year * 4 + metro.quarter - 1
    metro = metro.pivot(index="q", columns="code", values="index").astype(float)
    metro.columns = metro.columns.astype(str)
    house = by_quarter(fed_series(cache, "STHPI"))
    jobs = by_quarter(fed_series(cache, "UR"))

    d, held, fails = load(cache)
    known = set(metro.columns)
    d["metro"] = np.where(d.cbsa_div_no.isin(known), d.cbsa_div_no, np.where(d.cbsa_no.isin(known), d.cbsa_no, "none"))
    d = pd.concat([d, local_figures(d, metro, house, jobs, None)], axis=1)
    print(f"{len(d):,} bank-quarters; filled in: " + ", ".join(f"{c} {d[c].notna().mean():.0%}" for c in LOCAL)
          + f"; metro index {np.mean(~np.isnan(lookup(metro, d.q, d.metro))):.0%}")

    first = d[(d.as_of_date.dt.month == 12) & d.as_of_date.dt.year.isin(CHECK_YEARS)].copy()
    for year in CHECK_YEARS:
        rows = first.as_of_date.dt.year == year
        old_house, old_jobs = (by_quarter(fed_series(cache, s, f"{year}-12-29")) for s in ("STHPI", "UR"))
        q, state = first.q[rows], first.stalp[rows]
        for name, new, old in zip(LOCAL[:2], changes(house), changes(old_house), strict=True):
            shift = lookup(old, q, state) - lookup(new, q, state)
            first.loc[rows, name] += shift
            print(f"  first published, {year}: {name} moves by {np.nanmean(shift):+.2f} on average, {np.nanmean(np.abs(shift)):.2f} in size")
        first.loc[rows, "unemployment"] = lookup(old_jobs, q, state)
        first.loc[rows, "unemployment_1y"] = lookup(old_jobs - old_jobs.shift(4), q, state)

    base, more = list(FEATURES), [*FEATURES, *LOCAL]
    work = [("today", d, base, None), ("local", d, more, first)]
    for seed in (1, 2, 3):
        wrong = d.drop(columns=list(LOCAL)).join(local_figures(d, metro, house, jobs, seed))
        work.append((f"wrong places {seed}", wrong, more, None))
    keep = ["as_of_date", "failed_within_12m", *more]
    work = [(n, f[[c for c in keep if c in f]], cols, o[["as_of_date", *more]] if o is not None else None) for n, f, cols, o in work]
    with ProcessPoolExecutor(max_workers=4) as pool:
        results = {name: (s, o) for name, s, o in pool.map(train_and_score, work)}

    pd.to_pickle({n: s for n, (s, _) in results.items()} | {"rows": d[["cert", "as_of_date"]]}, cache / "scores.pkl")
    published = query("select cert, as_of_date, score from iceberg.ds.bank_watch_scores where year(as_of_date) between 2001 and 2025")
    published["as_of_date"] = pd.to_datetime(published.as_of_date)
    same = d.assign(mine=results["today"][0])[["cert", "as_of_date", "mine"]].merge(published, on=["cert", "as_of_date"])
    print(f"check: rebuilt scores of today against the table: {len(same):,} rows, largest difference {np.abs(same.mine - same.score).max():.2e}")

    found = {n: counties_found(d, s, held, fails) for n, (s, _) in results.items()}
    table = pd.DataFrame({"possible": found["today"].possible, **{n: f.found for n, f in found.items()}})
    print(table[table.possible > 0].to_string())
    total = table.sum()
    print("all: " + ", ".join(f"{n} {v}" for n, v in total.items()))
    caught = {n: {p: banks_caught(d, s, *p) for p in ((2001, 2006), (2007, 2013), (2014, 2025))} for n, (s, _) in results.items()}
    for n, periods in caught.items():
        print(f"  banks caught, 25 a quarter, {n}: " + ", ".join(f"{p[0]}-{p[1]} {c} of {f}" for p, (c, f) in periods.items()))
    replaced = results["local"][0].copy()
    replaced[first.index] = results["local"][1]
    original = counties_found(d, replaced, held, fails).found
    years = list(CHECK_YEARS)
    wrong = np.mean([total[f"wrong places {s}"] for s in (1, 2, 3)])
    start = table.loc[[2007, 2008]].sum()
    print(f"1. {total['local']} of {total['possible']}, needed 230: {total['local'] >= 230}")
    print(f"2. start of the crisis {start['local']} of {start['possible']}, today {start['today']}, needed 60: {start['local'] >= 60}")
    print(f"3. calm years {caught['local'][(2014, 2025)][0]}, needed 42: {caught['local'][(2014, 2025)][0] >= 42}")
    print(f"4. wrong places {wrong:.1f}, gain {total['local'] - wrong:.1f}, needed 22: {total['local'] - wrong >= 22}")
    now, then = table.loc[years, "local"].sum(), original[years].sum()
    print(f"5. first published figures {then} against {now}, needed {0.9 * now:.1f}: {then >= 0.9 * now}")


if __name__ == "__main__":
    main()
