"""Computes docs/experiments/2026-12-30-early-weakening-second-try.md. Needs the published FDIC tables.

Usage: python scripts/experiments/early_weakening_second_try.py [--cache DIR]
Prints totals only, no names of banks that are still open.
"""

from __future__ import annotations

import argparse
from pathlib import Path

import numpy as np
import pandas as pd
from early_weakening import BUDGET, PERIODS, RATIOS, load, outcomes, prepare, quarter_number, walk_forward

from ledgerflow.watch.model import FEATURES

MOVING = ("rbc1aaj", "noncurrent_assets_to_assets_pct", "ntlnlsr", "efficiency_ratio_pct", "net_loans_to_deposits_pct",
          "uninsured_deposits_pct")
MIN_NEIGHBOURS = 5


def load_state(cache: Path | None) -> pd.DataFrame:
    file = cache / "early_state.pkl" if cache else None
    if file and file.exists():
        return pd.read_pickle(file)
    from ledgerflow.watch import store

    state = store.load_published_inputs().frame[["cert", "as_of_date", "stalp"]].copy()
    state["as_of_date"] = pd.to_datetime(state.as_of_date)
    if file:
        state.to_pickle(file)
    return state


def median_of_others(values: np.ndarray) -> np.ndarray:
    """For each row, the median of all other rows that have a value; empty with fewer than MIN_NEIGHBOURS of them."""
    out = np.full(len(values), np.nan)
    has = ~np.isnan(values)
    ordered = np.sort(values[has])
    n = len(ordered)

    def middle(skip: np.ndarray | None, size: int) -> np.ndarray | float:
        low, high = (size - 1) // 2, size // 2
        if skip is None:
            return (ordered[low] + ordered[high]) / 2
        return (ordered[low + (low >= skip)] + ordered[high + (high >= skip)]) / 2

    if n - 1 >= MIN_NEIGHBOURS:
        out[has] = middle(np.searchsorted(ordered, values[has]), n - 1)
    if n >= MIN_NEIGHBOURS:
        out[~has] = middle(None, n)
    return out


def add_figures(frame: pd.DataFrame, state: pd.DataFrame, money: pd.DataFrame) -> tuple[pd.DataFrame, list[str]]:
    d = frame.merge(state, on=["cert", "as_of_date"], how="left", validate="one_to_one")
    d["q"] = quarter_number(pd.to_datetime(d.feature_report_date))
    for c in (*MOVING, "roa"):
        d[c] = pd.to_numeric(d[c], errors="coerce").astype(float)
    assert not d.duplicated(["cert", "q"]).any()

    def ago(column: str, quarters: int) -> np.ndarray:
        """The bank's own value that many quarters earlier; empty when it did not report then."""
        return d.set_index(["cert", "q"])[column].reindex(pd.MultiIndex.from_arrays([d.cert, d.q - quarters])).to_numpy()

    names = []
    for c in MOVING:
        d[f"change_{c}"] = d[c].to_numpy() - ago(c, 4)
        names.append(f"change_{c}")
    recent = np.stack([ago("roa", k) for k in range(4)])
    d["lowest_roa"] = np.where(np.isnan(recent).all(axis=0), np.nan, np.nanmin(np.where(np.isnan(recent), np.inf, recent), axis=0))

    d = d.merge(outcomes(money)[["cert", "q", "last4"]], on=["cert", "q"], how="left", validate="one_to_one")
    d["made_loss"] = np.where(d.last4.isna(), np.nan, (d.last4 < 0).astype(float))
    groups = d.groupby(["stalp", "q"]).indices
    roa, bad, loss = d.roa.to_numpy(), d.noncurrent_assets_to_assets_pct.to_numpy(), d.made_loss.to_numpy()
    s_roa, s_bad, s_loss = (np.full(len(d), np.nan) for _ in range(3))
    for rows in groups.values():
        s_roa[rows], s_bad[rows] = median_of_others(roa[rows]), median_of_others(bad[rows])
        known = ~np.isnan(loss[rows])
        others = known.sum() - known
        with np.errstate(invalid="ignore", divide="ignore"):
            s_loss[rows] = np.where(others >= MIN_NEIGHBOURS, (np.nansum(loss[rows]) - np.where(known, loss[rows], 0)) / others, np.nan)
    d["state_roa"], d["state_bad"], d["state_loss_share"] = s_roa, s_bad, s_loss
    d["change_state_bad"] = d.state_bad.to_numpy() - ago("state_bad", 4)
    names += ["lowest_roa", "state_roa", "state_bad", "change_state_bad", "state_loss_share"]
    return d.drop(columns=["q", "last4", "made_loss", "stalp"]), names


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path)
    cache = parser.parse_args().cache
    frame, money = load(cache)
    frame, extra = add_figures(frame, load_state(cache), money)
    s = prepare(frame, money)
    print("new figures filled, 2014 on:", (s[s.as_of_date.dt.year >= 2014][extra].notna().mean() * 100).round(0).astype(int).to_dict())
    s["r_first"] = walk_forward(s)
    s["r_second"] = walk_forward(s, features=(*FEATURES, *extra))
    s["r_failure"] = s.score
    s = s[(s.as_of_date.dt.year >= 2001) & s.closed]
    methods = {"second model": "r_second", "first model": "r_first", "failure score": "r_failure", **RATIOS}
    result = {}
    for column in methods.values():
        order = s.sort_values(["as_of_date", column, "cert"], ascending=[True, False, True], na_position="last")
        s.loc[order.index, f"in_{column}"] = order.groupby("as_of_date").cumcount() < BUDGET
    for period, (a, b) in PERIODS.items():
        known = s[s.as_of_date.dt.year.between(a, b) & s.known]
        weak = known[known.y].cert.nunique()
        print(f"\n{period}: {weak} banks weakened")
        for name, column in methods.items():
            listed = known[known[f"in_{column}"].astype(bool)]
            result[period, name] = (listed[listed.y].cert.nunique(), listed.y.mean())
            print(f"  {name:<16} caught {result[period, name][0]:>4} ({result[period, name][0] / weak:.0%}), listings followed by "
                  f"weakening {listed.y.mean():.2%}")
    late, crisis = "2014-2025", "2007-2013"
    new, first = result[late, "second model"], result[late, "first model"]
    marks = {
        "1. at least 20% more than the best ratio, 2014-2025": new[0] >= 1.2 * max(result[late, r][0] for r in RATIOS),
        "2. no fewer than the best ratio, 2007-2013": result[crisis, "second model"][0] >= max(result[crisis, r][0] for r in RATIOS),
        "3. one in ten listings followed by weakening, 2014-2025": new[1] >= 0.10,
        "4. at least 10% more than the failure score, 2014-2025": new[0] >= 1.1 * result[late, "failure score"][0],
        "5. better than the first model, 2014-2025": new[1] > first[1] and new[0] >= first[0],
    }
    print()
    for text, ok in marks.items():
        print(f"{'pass' if ok else 'FAIL'}  {text}")


if __name__ == "__main__":
    main()
