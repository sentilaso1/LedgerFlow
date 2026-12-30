"""Computes docs/experiments/2026-12-30-rank-jumps.md. Needs ds.bank_watch_scores (python -m ledgerflow.watch run).

Usage: python scripts/experiments/rank_jumps.py
Prints totals only, no names of banks that are still open.
"""

from __future__ import annotations

import pandas as pd

PERIODS = {"2001-2006": (2001, 2006), "2007-2013": (2007, 2013), "2014-2025": (2014, 2025)}
YEAR = pd.Timedelta(days=365)


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    from ledgerflow.ops.store import PostgresOpsStore
    from ledgerflow.watch.store import _default_catalog

    cat = _default_catalog()
    s = cat.load_table("ds.bank_watch_scores").scan(
        selected_fields=("cert", "as_of_date", "score", "score_rank", "banks_ranked", "run_risk_flag")).to_arrow().to_pandas()
    s["as_of_date"] = pd.to_datetime(s.as_of_date)
    pub = PostgresOpsStore.from_env().get_current_publications()["marts.fct_bank_failure"]
    f = cat.load_table("marts.fct_bank_failure").scan(
        snapshot_id=int(pub.snapshot_id), selected_fields=("cert", "faildate", "restype")).to_arrow().to_pandas()
    f = f[(f.restype == "FAILURE") & f.cert.notna()].copy()
    f["faildate"] = pd.to_datetime(f.faildate)
    return s, f


def mark_jumps(s: pd.DataFrame) -> pd.DataFrame:
    dates = sorted(s.as_of_date.unique())
    number = {d: i for i, d in enumerate(dates)}
    s = s.assign(n=s.as_of_date.map(number), top=s.score_rank <= 0.10 * s.banks_ranked,
                 listed=(s.score_rank <= 25) | s.run_risk_flag.fillna(False).astype(bool))
    before = s[["cert", "n", "score", "top"]].assign(n=lambda d: d.n + 1)
    s = s.merge(before, on=["cert", "n"], how="left", suffixes=("", "_before"), validate="one_to_one")
    known = s.score_before.notna()
    s["jump"] = known & (s.score >= 5 * s.score_before) & s.top & ~s.top_before.eq(True) & ~s.listed
    return s


def main() -> None:
    s, failures = load()
    s = mark_jumps(s)
    cutoff = failures.faildate.max()
    dates = failures.groupby("cert").faildate.apply(list).to_dict()
    s["failed"] = [any(d < x <= d + YEAR for x in dates.get(c, ())) for c, d in zip(s.cert, s.as_of_date, strict=True)]
    every_quarter = s  # the review list counts in quarters that are still open, too
    s = s[s.as_of_date + YEAR <= cutoff]
    rate, alerts, new = {}, {}, {}
    for period, (a, b) in PERIODS.items():
        p = s[s.as_of_date.dt.year.between(a, b)]
        jumps, neighbours = p[p.jump], []
        for day, group in p[p.top & ~p.listed].groupby("as_of_date"):
            others = group[~group.jump]
            for rank in jumps[jumps.as_of_date == day].score_rank:
                near = others.assign(gap=(others.score_rank - rank).abs()).nsmallest(5, ["gap", "score_rank"])
                neighbours.append(near)
        near = pd.concat(neighbours)
        rate[period] = (jumps.failed.mean(), near.failed.mean())
        alerts[period] = len(jumps) / p.as_of_date.nunique()
        caught, jumped = 0, set(jumps.cert)
        for cert, days in dates.items():
            for x in days:
                if cert in jumped:
                    year = every_quarter[(every_quarter.cert == cert) & (every_quarter.as_of_date < x) & (every_quarter.as_of_date >= x - YEAR)]
                    in_period = year.jump & year.as_of_date.dt.year.between(a, b)
                    caught += bool(in_period.any() and not year.listed.any())
        new[period] = caught
        first = jumps.as_of_date.dt.quarter == 1
        print(f"{period}: {len(jumps):,} jumps ({alerts[period]:.1f} per quarter; {first.mean():.0%} dated January to March), "
              f"{jumps.failed.sum()} followed by failure = {rate[period][0]:.2%}; five neighbours in rank {near.failed.sum()} of {len(near):,} "
              f"= {rate[period][1]:.2%}; median rank {jumps.score_rank.median():.0f} against {near.score_rank.median():.0f}; "
              f"failures only the jump caught: {caught}")
        other = jumps[~first]
        print(f"   without January to March: {len(other):,} jumps, {other.failed.sum()} followed by failure = {other.failed.mean():.2%}")
    marks = {
        "1. at least twice the failure rate of neighbours, 2007-2013 and 2014-2025":
            all(rate[p][0] >= 2 * rate[p][1] and rate[p][0] > 0 for p in ("2007-2013", "2014-2025")),
        "2. at least 3 failures that only the jump caught, 2014-2025": new["2014-2025"] >= 3,
        "3. at most 25 alerts per quarter, 2014-2025": alerts["2014-2025"] <= 25,
    }
    for text, ok in marks.items():
        print(f"{'pass' if ok else 'FAIL'}  {text}")


if __name__ == "__main__":
    main()
