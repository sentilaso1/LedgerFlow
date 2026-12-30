"""Replay of docs/experiments/2026-12-30-rate-and-run-scenarios.md. Needs the published FDIC and macro tables.

Usage: python scripts/experiments/rate_and_run_scenarios.py [--cache FILE]
Prints failed banks by name; for banks that are still open it prints counts only.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from ledgerflow.watch.scenario import EQUITY_LINE_PCT, breaking_point

DEFAULT_OUTFLOW = 0.40
CASES = {24735: "Silicon Valley Bank", 57053: "Signature", 59017: "First Republic", 32633: "Washington Mutual",
         29730: "IndyMac"}
RUNS_2023 = (24735, 57053, 59017)


def load(cache: Path | None) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, pd.Series]:
    if cache and cache.exists():
        return pd.read_pickle(cache)
    from ledgerflow.ops.store import PostgresOpsStore
    from ledgerflow.watch.store import _default_catalog

    pubs = PostgresOpsStore.from_env().get_current_publications()
    cat = _default_catalog()

    def read(table: str, fields: tuple[str, ...]) -> pd.DataFrame:
        scan = cat.load_table(table).scan(snapshot_id=int(pubs[table].snapshot_id), selected_fields=fields)
        return scan.to_arrow().to_pandas()

    solvency = read("marts.fct_bank_solvency", ("cert", "repdte", "as_of_date", "name", "asset", "eqtot", "dep", "depuninsured",
                                                "scaf", "scaa", "schf", "scha", "htm_unrealized_loss", "run_risk_flag"))
    cash = read("marts.fct_bank_quarter", ("cert", "repdte", "chbal"))
    bank = solvency.merge(cash, on=["cert", "repdte"], validate="one_to_one")
    for c in ("asset", "eqtot", "dep", "depuninsured", "scaf", "scaa", "schf", "scha", "htm_unrealized_loss", "chbal"):
        bank[c] = pd.to_numeric(bank[c], errors="coerce").astype(float)
    for c in ("repdte", "as_of_date"):
        bank[c] = pd.to_datetime(bank[c])
    failures = read("marts.fct_bank_failure", ("cert", "name", "faildate", "restype"))
    failures = failures[(failures.restype == "FAILURE") & failures.cert.notna()]
    failures["faildate"] = pd.to_datetime(failures.faildate)
    scores = cat.load_table("ds.bank_watch_scores").scan(
        selected_fields=("cert", "as_of_date", "score_rank", "run_risk_flag")).to_arrow().to_pandas()
    scores["as_of_date"] = pd.to_datetime(scores.as_of_date)
    curve = read("marts.fct_yield_curve_daily", ("curve_date", "y_5y"))
    yields = curve.assign(curve_date=pd.to_datetime(curve.curve_date)).set_index("curve_date").y_5y.astype(float).sort_index()
    out = (bank, failures, scores, yields)
    if cache:
        pd.to_pickle(out, cache)
    return out


def bond_loss(bank: pd.DataFrame, day: str) -> tuple[float, float]:
    """Total loss on all bonds and their value at cost, for banks that report both portfolios."""
    q = bank[(bank.repdte == day) & bank[["scaf", "scaa", "schf", "scha"]].notna().all(axis=1)]
    q = q[~((q.schf == 0) & (q.scha > 0))]
    cost = (q.scaa + q.scha).sum()
    return float(cost - (q.scaf + q.schf).sum()), float(cost)


def rate_step(bank: pd.DataFrame, yields: pd.Series) -> float:
    def change(a: str, b: str) -> tuple[float, float, float]:
        (la, ca), (lb, cb) = bond_loss(bank, a), bond_loss(bank, b)
        return lb / cb - la / ca, float(yields.asof(b) - yields.asof(a)), cb

    share, dy, _ = change("2012-12-31", "2013-12-31")
    duration = 100 * share / dy
    share22, dy22, cost22 = change("2021-12-31", "2022-09-30")
    predicted, real = duration * dy22 / 100 * cost22 / 1e6, share22 * cost22 / 1e6
    print(f"D from 2013: loss share {100 * share:.2f} points for {dy:.2f} points of yield -> D = {duration:.2f}")
    print(f"2022 test: yield +{dy22:.2f}, predicted extra loss ${predicted:,.0f}B, real ${real:,.0f}B, "
          f"ratio {predicted / real:.2f} ({'pass' if 2 / 3 <= predicted / real <= 4 / 3 else 'FAIL'})")
    return duration


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path)
    bank, failures, scores, yields = load(parser.parse_args().cache)
    rate_step(bank, yields)

    b = bank.copy()
    needed = ["chbal", "scaf", "schf", "htm_unrealized_loss", "eqtot", "asset", "depuninsured"]
    b["assessed"] = b[needed].notna().all(axis=1) & (b.depuninsured > 0) & (b.asset > 0)
    a = b[b.assessed].copy()
    a["bp"], a["short_of_equity"] = breaking_point(
        cash=a.chbal, afs=a.scaf, htm=a.schf, htm_loss=a.htm_unrealized_loss, equity=a.eqtot, assets=a.asset,
        uninsured=a.depuninsured)

    print(f"\nReplay, no rate change, {DEFAULT_OUTFLOW:.0%} of uninsured deposits leave, last public report before the failure")
    called = {}
    for cert, label in CASES.items():
        fail = failures[failures.cert == cert].faildate.min()
        last = b[(b.cert == cert) & (b.as_of_date < fail)].sort_values("repdte").tail(1)
        if last.empty or not last.assessed.iloc[0]:
            print(f"  {label}: failed {fail:%Y-%m-%d}, cannot be assessed: "
                  f"{[c for c in needed if last.empty or pd.isna(last[c].iloc[0]) or last[c].iloc[0] == 0]}")
            called[cert] = False
            continue
        r = a.loc[last.index[0]]
        called[cert] = bool(r.bp < DEFAULT_OUTFLOW)
        borrow = max(0.0, DEFAULT_OUTFLOW * r.depuninsured - r.chbal - r.scaf - r.schf)
        print(f"  {label}: failed {fail:%Y-%m-%d}, report {r.repdte:%Y-%m-%d}, uninsured {r.depuninsured / r.dep:.0%}, breaking point "
              f"{r.bp:.1%} ({'equity' if r.short_of_equity else 'cash and bonds'}), must borrow ${borrow / 1e6:.1f}B, "
              f"{'CALLED' if called[cert] else 'missed'}")

    m = a.merge(scores, on=["cert", "as_of_date"], how="inner", suffixes=("", "_s"))
    first_fail = failures.groupby("cert").faildate.apply(list)
    m["failed12"] = [any(d < f <= d + pd.Timedelta(days=365) for f in first_fail.get(c, [])) for c, d in
                     zip(m.cert, m.as_of_date, strict=True)]
    m["low"] = m.bp < DEFAULT_OUTFLOW
    m["listed"] = (m.score_rank <= 25) | m.run_risk_flag_s
    per_q = m[m.low & ~m.listed].groupby("as_of_date").cert.nunique()
    window = per_q[(per_q.index >= "2022-01-01") & (per_q.index < "2025-01-01")]
    print(f"\nBanks below {DEFAULT_OUTFLOW:.0%} not on the review list, quarters 2022 to 2024: {window.min()} to {window.max()}")
    cutoff = failures.faildate.max()
    done = m[(m.as_of_date >= "2014-01-01") & (m.as_of_date + pd.Timedelta(days=365) <= cutoff)]
    rate = {}
    for low, g in done.groupby("low"):
        rate[low] = g[g.failed12].cert.nunique() / g.cert.nunique()
        print(f"  since 2014, breaking point {'below' if low else 'at or above'} 40%: {g.cert.nunique():,} banks, "
              f"{g[g.failed12].cert.nunique()} failed within 12 months ({rate[low]:.2%}); by report {g.failed12.sum()} of {len(g):,} "
              f"({g.failed12.mean():.3%})")
    caught_before = set(done[done.listed & done.failed12].cert)
    new = set(done[done.low & done.failed12].cert) - caught_before
    names = failures.set_index("cert").name
    print("  failures below 40% that both checks missed:", sorted(str(names[c]) for c in new) or "none")
    q = a[(a.repdte >= "2014-01-01")]
    share = 1 - len(q) / len(b[b.repdte >= "2014-01-01"])
    print(f"  reports since 2014 that cannot be assessed: {share:.0%}")

    marks = {
        "1. two of three 2023 failures below 40%": sum(called[c] for c in RUNS_2023) >= 2,
        "2. at most 25 extra banks in every quarter 2022 to 2024": window.max() <= 25,
        "3. fail more often, and at least one new catch": rate.get(True, 0) > rate.get(False, 0) and bool(new),
    }
    print()
    for k, ok in marks.items():
        print(f"{'pass' if ok else 'FAIL'}  {k}")
    latest = a[a.repdte == a.repdte.max()]
    print(f"\nLatest quarter: {len(latest):,} assessed; below 40%: {(latest.bp < DEFAULT_OUTFLOW).sum()}; equity line {EQUITY_LINE_PCT}%")
    print("breaking point quantiles", np.round(latest.bp.quantile([0.01, 0.05, 0.25, 0.5]).to_numpy(), 2))


if __name__ == "__main__":
    main()
