"""Computes docs/experiments/2026-12-30-early-weakening.md. Needs the published FDIC tables.

Usage: python scripts/experiments/early_weakening.py [--cache DIR]
Prints totals only, no names of banks that are still open.
"""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from ledgerflow.watch.model import (
    ENSEMBLE_SEEDS,
    FEATURES,
    NEGATIVE_SAMPLE_FRACTION,
    NEGATIVE_SAMPLE_WEIGHT,
    _build_classifier,
)

BUDGET = 50
PERIODS = {"2001-2006": (2001, 2006), "2007-2013": (2007, 2013), "2014-2025": (2014, 2025)}
RATIOS = {"least capital": "r_capital", "least income": "r_income", "most bad assets": "r_bad"}


def load(cache: Path | None) -> tuple[pd.DataFrame, pd.DataFrame]:
    from ledgerflow.watch import store

    file = cache / "early.pkl" if cache else None
    if file and file.exists():
        return pd.read_pickle(file)
    frame = store.load_published_inputs().frame
    cat = store._default_catalog()
    pubs = store.PostgresOpsStore.from_env().get_current_publications()
    money = cat.load_table("marts.fct_bank_quarter").scan(
        snapshot_id=int(pubs["marts.fct_bank_quarter"].snapshot_id),
        selected_fields=("cert", "repdte", "netinc", "eqtot", "rbc1aaj"),
    ).to_arrow().to_pandas()
    scores = cat.load_table("ds.bank_watch_scores").scan(selected_fields=("cert", "as_of_date", "score")).to_arrow().to_pandas()
    keep = ["cert", "as_of_date", "feature_report_date", "failed_within_12m", "label_cutoff_date", *dict.fromkeys(FEATURES)]
    frame = frame[keep].copy()
    frame["as_of_date"] = pd.to_datetime(frame.as_of_date)
    scores["as_of_date"] = pd.to_datetime(scores.as_of_date)
    out = (frame.merge(scores, on=["cert", "as_of_date"], how="left"), money)
    if file:
        pd.to_pickle(out, file)
    return out


def quarter_number(day: pd.Series) -> pd.Series:
    return day.dt.year * 4 + day.dt.quarter - 1


def outcomes(money: pd.DataFrame) -> pd.DataFrame:
    """Per bank and quarter: income of the last and the next four quarters, and the lowest capital ahead."""
    m = money.copy()
    for c in ("netinc", "eqtot", "rbc1aaj"):
        m[c] = pd.to_numeric(m[c], errors="coerce").astype(float)
    m["q"] = quarter_number(pd.to_datetime(m.repdte))
    m = m.set_index(["cert", "q"]).sort_index()
    assert m.index.is_unique

    def at(column: str, shift: pd.Series | int) -> np.ndarray:
        keys = pd.MultiIndex.from_arrays([m.index.get_level_values(0), m.index.get_level_values(1) + shift])
        return m[column].reindex(keys).to_numpy()

    in_year = m.index.get_level_values(1).to_numpy() % 4  # 0 for March, 3 for December
    to_december = 3 - in_year
    ytd = m.netinc.to_numpy()
    rest_of_year = np.where(in_year == 3, 0.0, at("netinc", to_december) - ytd)
    m["next4"] = at("netinc", 4) + rest_of_year
    m["last4"] = np.where(in_year == 3, ytd, ytd + at("netinc", -(in_year + 1)) - at("netinc", -4))
    # income from today to each of the next three reports, for banks whose reports stop before the fourth
    lost = np.zeros(len(m), dtype=bool)
    for k in range(1, 4):
        same_year = in_year + k <= 3
        so_far = np.where(same_year, at("netinc", k) - ytd, rest_of_year + at("netinc", k))
        gone = np.isnan(np.stack([at("eqtot", j) for j in range(k + 1, 5)])).all(axis=0)
        lost |= gone & (so_far <= -0.10 * m.eqtot.to_numpy())
    m["lost_before_it_stopped"] = lost
    ahead = np.stack([at("rbc1aaj", k) for k in range(1, 5)])
    m["reports_ahead"] = (~np.isnan(np.stack([at("eqtot", k) for k in range(1, 5)]))).sum(axis=0)
    m["low_capital"] = (ahead < 5).any(axis=0)
    return m.reset_index()[["cert", "q", "eqtot", "next4", "last4", "low_capital", "reports_ahead", "lost_before_it_stopped"]]


def prepare(frame: pd.DataFrame, money: pd.DataFrame) -> pd.DataFrame:
    d = frame.copy()
    d["q"] = quarter_number(pd.to_datetime(d.feature_report_date))
    d = d.merge(outcomes(money), on=["cert", "q"], how="left", validate="one_to_one")
    d["sound"] = (d.rbc1aaj.astype(float) >= 7) & (d.last4 > 0) & (d.eqtot > 0)
    loss = (d.next4 <= -0.10 * d.eqtot) | d.lost_before_it_stopped.eq(True)
    d["y"] = d.low_capital.fillna(False).astype(bool) | loss | d.failed_within_12m.fillna(False).astype(bool)
    d["known"] = d.y | ((d.reports_ahead == 4) & d.next4.notna())
    cutoff = pd.to_datetime(d.label_cutoff_date).max()
    d["closed"] = d.as_of_date + pd.Timedelta(days=365) <= cutoff
    d["reason_capital"], d["reason_loss"] = d.low_capital, loss
    s = d[d.sound].copy()
    s["r_capital"] = -s.rbc1aaj.astype(float)
    s["r_income"] = -(s.last4 / s.eqtot)
    s["r_bad"] = s.noncurrent_assets_to_assets_pct.astype(float) / s.equity_to_assets_pct.astype(float).clip(lower=0.01)
    return s.sort_values(["as_of_date", "cert"]).reset_index(drop=True)


def walk_forward(s: pd.DataFrame, features: tuple[str, ...] = FEATURES) -> np.ndarray:
    x = s[list(features)].to_numpy(dtype=np.float32)
    y, year = s.y.to_numpy(), s.as_of_date.dt.year.to_numpy()
    ends = (s.as_of_date + pd.Timedelta(days=365)).to_numpy()
    usable = s.known.to_numpy()
    total = np.zeros(len(s))

    def fit(year_to_score: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
        keep = y | (np.random.default_rng(seed).random(len(s)) < NEGATIVE_SAMPLE_FRACTION)
        train = usable & keep & (ends < np.datetime64(f"{year_to_score}-01-01"))
        rows = np.flatnonzero(year == year_to_score)
        model = _build_classifier(seed).fit(x[train], y[train], sample_weight=np.where(y[train], 1.0, NEGATIVE_SAMPLE_WEIGHT))
        return rows, model.predict_proba(x[rows])[:, 1]

    jobs = [(yr, seed) for yr in range(2001, year.max() + 1) for seed in ENSEMBLE_SEEDS]
    with ThreadPoolExecutor(2) as pool:
        for rows, p in pool.map(lambda job: fit(*job), jobs):
            total[rows] += p / len(ENSEMBLE_SEEDS)
    return total


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path)
    s = prepare(*load(parser.parse_args().cache))
    s["r_new"] = walk_forward(s)
    s["r_failure"] = s.score
    s = s[(s.as_of_date.dt.year >= 2001) & s.closed]
    methods = {"new model": "r_new", "failure score": "r_failure", **RATIOS}
    for column in methods.values():
        order = s.sort_values(["as_of_date", column, "cert"], ascending=[True, False, True], na_position="last")
        s.loc[order.index, f"in_{column}"] = order.groupby("as_of_date").cumcount() < BUDGET

    result: dict[tuple[str, str], tuple[int, int, float]] = {}
    for period, (a, b) in PERIODS.items():
        p = s[s.as_of_date.dt.year.between(a, b)]
        known = p[p.known]
        bad = known[known.y]
        print(f"\n{period}: {len(p):,} reports of sound banks, outcome unknown {1 - len(known) / len(p):.1%}, "
              f"{bad.cert.nunique()} banks weakened (failed within the year: {bad[bad.failed_within_12m.astype(bool)].cert.nunique()}, "
              f"capital: {bad[bad.reason_capital.astype(bool)].cert.nunique()}, loss: {bad[bad.reason_loss].cert.nunique()})")
        for name, column in methods.items():
            listed = known[known[f"in_{column}"].astype(bool)]
            caught, precision = listed[listed.y].cert.nunique(), listed.y.mean()
            result[period, name] = (caught, bad.cert.nunique(), precision)
            print(f"  {name:<16} caught {caught:>4} ({caught / bad.cert.nunique():.0%}), listings followed by weakening "
                  f"{precision:.1%}, different banks listed {p[p[f'in_{column}'].astype(bool)].cert.nunique():,}")

    late, crisis = "2014-2025", "2007-2013"
    best_late, best_crisis = (max(result[p, r][0] for r in RATIOS) for p in (late, crisis))
    new = result[late, "new model"]
    marks = {
        "1. at least 20% more than the best ratio, 2014-2025": new[0] >= 1.2 * best_late,
        "2. no fewer than the best ratio, 2007-2013": result[crisis, "new model"][0] >= best_crisis,
        "3. one in ten listings followed by weakening, 2014-2025": new[2] >= 0.10,
        "4. at least 10% more than the failure score, 2014-2025": new[0] >= 1.1 * result[late, "failure score"][0],
    }
    print()
    for text, ok in marks.items():
        print(f"{'pass' if ok else 'FAIL'}  {text}")


if __name__ == "__main__":
    main()
