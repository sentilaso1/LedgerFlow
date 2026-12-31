"""County exposure to failing banks: docs/experiments/2026-12-31-county-exposure.md.

Usage: python scripts/experiments/county_exposure.py
Prints totals only. No bank is named.
"""

from __future__ import annotations

import os

import numpy as np
import pandas as pd

HIT_SHARE = 0.10
CLEAN_SHARE = 0.01
TOP = 100
MIN_BRANCHES = 5
MAX_CONTROLS = 5
BOOTSTRAPS = 2000
EQUITY_EDGES = [-np.inf, 2, 4, 6, 8, 10, np.inf]
YEAR_DAYS = pd.Timedelta(days=365)


def query(sql: str) -> pd.DataFrame:
    from trino.dbapi import connect

    cur = connect(host=os.getenv("TRINO_HOST", "127.0.0.1"), port=int(os.getenv("TRINO_PORT", "8080")), user="engineer").cursor()
    cur.execute(sql)
    rows = cur.fetchall()
    return pd.DataFrame(rows, columns=[c[0] for c in cur.description])


def load() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    held = query("""select cast(year as integer) as year, cast(stcntybr as integer) as county, cast(cert as integer) as cert,
                           sum(cast(depsumbr as double)) as dep, count(*) as branches
                    from iceberg.bronze.fdic_branches group by 1, 2, 3""")
    fails = query("""select cert, min(faildate) as faildate from iceberg.marts.fct_bank_failure
                     where restype = 'FAILURE' and cert is not null and faildate >= date '1994-07-01' group by cert""")
    scores = query("""select cert, as_of_date, score from iceberg.ds.bank_watch_scores
                      where month(as_of_date) = 12 and year(as_of_date) between 2001 and 2024""")
    equity = query("""select cert, as_of_date, equity_to_assets_pct as eq, failed_within_12m as failed, label_complete
                      from iceberg.ds.bank_failure_features where equity_to_assets_pct is not null""")
    for frame, col in ((fails, "faildate"), (scores, "as_of_date"), (equity, "as_of_date")):
        frame[col] = pd.to_datetime(frame[col])
    total = held.groupby(["year", "county"]).dep.transform("sum")
    held = held[total > 0].copy()
    held["share"] = held.dep / total[total > 0]
    return held, fails, scores, equity


def simple_chances(equity: pd.DataFrame, as_of: pd.Timestamp) -> pd.DataFrame:
    """Chance of each bank on `as_of` from past failure rates of its equity group, closed outcomes only."""
    group = pd.cut(equity["eq"], EQUITY_EDGES, right=False, labels=False)
    past = (equity.as_of_date + YEAR_DAYS <= as_of) & equity.label_complete.astype(bool)
    rate = equity[past].groupby(group[past]).failed.mean()
    now = equity.as_of_date == as_of
    return pd.DataFrame({"cert": equity.cert[now], "chance": group[now].map(rate).astype(float)})


def question_one(held: pd.DataFrame, fails: pd.DataFrame, scores: pd.DataFrame, equity: pd.DataFrame) -> None:
    rows = []
    for as_of in sorted(scores.as_of_date.unique()):
        as_of = pd.Timestamp(as_of)
        june = held[held.year == as_of.year]
        window = fails[(fails.faildate > as_of) & (fails.faildate <= as_of + YEAR_DAYS)]
        lost = june[june.cert.isin(window.cert)].groupby("county").share.sum()
        hit = set(lost[lost >= HIT_SHARE].index)
        row = {"year": as_of.year, "failed": len(window), "hit": len(hit), "possible": min(TOP, len(hit))}
        lists = {
            "scores": scores[scores.as_of_date == as_of].rename(columns={"score": "chance"})[["cert", "chance"]],
            "simple": simple_chances(equity, as_of),
        }
        for name, chances in lists.items():
            merged = june.merge(chances, on="cert", how="inner")
            risk = (merged.share * merged.chance).groupby(merged.county).sum()
            risk = risk[risk > 0].reset_index(name="risk").sort_values(["risk", "county"], ascending=[False, True]).head(TOP)
            row[name] = len(hit & set(risk.county))
            row[f"{name}_expected"] = round(float(risk.risk.sum()), 1)
        row["lost_in_list"] = round(float(lost.sum()), 1)
        rows.append(row)
    table = pd.DataFrame(rows)
    print("Question 1\n" + table.to_string(index=False))
    possible = table.possible.sum()
    found = {n: table[n].sum() / possible for n in ("scores", "simple")}
    print(f"hit counties {table.hit.sum()}, could be listed {possible}; found by scores {table.scores.sum()} ({found['scores']:.1%}), "
          f"simple {table.simple.sum()} ({found['simple']:.1%})")
    print(f"1a at least 50%: {found['scores'] >= 0.5};  1b at least 5 points better: {found['scores'] - found['simple'] >= 0.05}")
    quiet = table[~table.year.isin([2008, 2009, 2010, 2011])]
    print("without the crisis lists 2008 to 2011: "
          + ", ".join(f"{n} {quiet[n].sum()}/{quiet.possible.sum()} = {quiet[n].sum() / quiet.possible.sum():.1%}" for n in ("scores", "simple")))


def question_two(held: pd.DataFrame, fails: pd.DataFrame) -> None:
    county = held.groupby(["year", "county"]).agg(branches=("branches", "sum"), dep=("dep", "sum")).reset_index()
    county["hhi"] = (held.assign(s2=held.share**2).groupby(["year", "county"]).s2.sum() * 1e4).to_numpy()
    by_key = county.set_index(["year", "county"])
    fails = fails.assign(june=fails.faildate.dt.year - (fails.faildate.dt.month < 7).astype(int))
    lost = held.merge(fails[["cert", "june"]], left_on=["cert", "year"], right_on=["cert", "june"]).groupby(["year", "county"]).share.sum()
    lost_wide = lost.unstack("year").reindex(columns=range(1994, 2027)).fillna(0.0)

    def change(col: str, c: int, a: int, b: int) -> float:
        try:
            start, end = by_key.at[(a, c), col], by_key.at[(b, c), col]
        except KeyError:
            return np.nan
        return end - start if col == "hhi" else 100.0 * (end / start - 1)

    seen: set[int] = set()
    records, without, small = [], 0, 0
    for y in range(1994, 2023):
        hits = lost_wide.index[lost_wide[y] >= HIT_SHARE]
        first = [c for c in hits if c not in seen]
        seen.update(first)
        if y < 1997:
            continue
        pool = county[(county.year == y) & (county.branches >= MIN_BRANCHES)].set_index("county")
        span = lost_wide[[k for k in range(y - 3, y + 3) if k in lost_wide.columns]].max(axis=1)
        dirty = set(span.index[span >= CLEAN_SHARE])
        for c in first:
            if c not in pool.index:
                small += 1
                continue
            me = pool.loc[c]
            near = pool[(pool.index // 1000 == c // 1000) & ~pool.index.isin(dirty) & pool.branches.between(me.branches / 2, me.branches * 2)]
            near = near.assign(gap=(np.log(near.dep) - np.log(me.dep)).abs()).sort_values("gap")
            rec = {"state": c // 1000, "year": y, "share": lost_wide.at[c, y], "controls": 0}
            controls = [k for k in near.index if k != c and not np.isnan(change("branches", k, y - 3, y)) and not np.isnan(change("branches", k, y, y + 3))]
            controls = controls[:MAX_CONTROLS]
            if not controls:
                without += 1
                continue
            rec["controls"] = len(controls)
            for col in ("branches", "dep", "hhi"):
                rec[f"{col}_after"] = change(col, c, y, y + 3) - np.mean([change(col, k, y, y + 3) for k in controls])
                rec[f"{col}_before"] = change(col, c, y - 3, y) - np.mean([change(col, k, y - 3, y) for k in controls])
            rec["own_after"] = change("branches", c, y, y + 3)
            records.append(rec)
    data = pd.DataFrame(records)
    print(f"\nQuestion 2: {len(data)} hit counties in {data.state.nunique()} states, fewer than {MIN_BRANCHES} branches {small}, no comparison county {without}, "
          f"missing outcome {data.branches_after.isna().sum()}, comparison counties {data.controls.mean():.1f} on average")
    rng = np.random.default_rng(7)
    groups = [g for _, g in data.groupby("state")]
    draws = [pd.concat([groups[i] for i in rng.integers(0, len(groups), len(groups))]) for _ in range(BOOTSTRAPS)]
    result = {}
    for col, unit in (("branches", "points"), ("dep", "points"), ("hhi", "HHI points")):
        for when in ("before", "after"):
            name = f"{col}_{when}"
            low, high = np.percentile([d[name].mean() for d in draws], [2.5, 97.5])
            result[name] = (data[name].mean(), low, high)
            print(f"  {name:16s} {data[name].mean():8.2f} {unit}, 95% range {low:.2f} to {high:.2f}, median {data[name].median():.2f}")
    print(f"  branches in the hit counties themselves: {data.own_after.mean():.1f}% in three years")
    after, before = result["branches_after"], result["branches_before"]
    print(f"2a at least 5 points more lost: {after[0] <= -5};  2b range below 0: {after[2] < 0};  2c before less than half: {abs(before[0]) < abs(after[0]) / 2}")
    big = data[data.share >= 0.25]
    print(f"  failed banks held 25% or more: {len(big)} counties, branches after {big.branches_after.mean():.2f}, before {big.branches_before.mean():.2f}")


def main() -> None:
    held, fails, scores, equity = load()
    print(f"{held.year.min()} to {held.year.max()}, {held.branches.sum():,} branch rows, {held.county.nunique():,} counties, {len(fails)} failures")
    question_one(held, fails, scores, equity)
    question_two(held, fails)


if __name__ == "__main__":
    main()
