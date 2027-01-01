"""Does the watchlist get worse when a capital ratio of 0 is read as "not reported"?

Rule and marks: docs/experiments/2027-01-01-unreported-capital-ratios.md. Prints totals only, never a bank.
Run `python scripts/experiments/unreported_capital_ratios.py` with the core services up.
"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score

from ledgerflow.watch import store
from ledgerflow.watch.model import MEMBER_COLUMNS, score_walk_forward

RATIOS = ("rbc1aaj", "rbcrwaj")
FIRST_COUNTED_FAILURE = pd.Timestamp(2011, 1, 1)
KEYS = ["cert", "as_of_date"]


def corrected(frame: pd.DataFrame) -> pd.DataFrame:
    out = frame.copy()
    for name in RATIOS:
        out.loc[(out[name] == 0) & (out["equity_to_assets_pct"] > 0), name] = np.nan
    return out


def found(rows: pd.DataFrame, rank: str, n: int) -> set[int]:
    return set(rows.loc[rows["failed_within_12m"].astype(bool) & (rows[rank] <= n), "cert"])


def main() -> int:
    inputs = store.load_published_inputs()
    frame = inputs.frame
    years = pd.to_datetime(frame["as_of_date"]).dt.year
    fixed = corrected(frame)
    for name in RATIOS:
        print(f"{name}: {int(fixed[name].isna().sum() - frame[name].isna().sum()):,} zeros become empty")

    with ThreadPoolExecutor(2) as pool:
        early = pool.submit(score_walk_forward, fixed[years <= 2006], first_year=2001)
        late = pool.submit(score_walk_forward, fixed, first_year=2010)
        new = pd.concat([early.result(), late.result()])

    old = store.load_stored_scores()
    if set(old["features_snapshot_id"]) != {inputs.features_snapshot_id}:
        raise RuntimeError("the stored scores belong to another snapshot")
    old = old[[*KEYS, "score", "score_rank"]].rename(columns={"score": "old_score", "score_rank": "old_rank"})
    both = new.merge(old, on=KEYS, validate="one_to_one")
    if len(both) != len(new):
        raise RuntimeError("some rows have no score in use")
    both["year"] = pd.to_datetime(both["as_of_date"]).dt.year
    done = both[both["label_complete"].astype(bool)]
    too_early = pd.to_datetime(done["label_faildate"]) < FIRST_COUNTED_FAILURE
    periods = {
        "2001 to 2006": done[done["year"] <= 2006],
        "failures from 2011, quarters to 2013": done[done["year"].between(2010, 2013) & ~too_early],
        "since 2014": done[done["year"] >= 2014],
    }
    for name, rows in periods.items():
        label = rows["failed_within_12m"].astype(bool)
        failed = rows.loc[label, "cert"].nunique()
        for n in (10, 25, 50, 100):
            a, b = found(rows, "old_rank", n), found(rows, "score_rank", n)
            print(
                f"{name}, list of {n}: in use {len(a)}, corrected {len(b)} of {failed} "
                f"(+{len(b - a)} -{len(a - b)})"
            )
        print(
            f"{name}: average precision in use {average_precision_score(label, rows['old_score']):.3f}, "
            f"corrected {average_precision_score(label, rows['score']):.3f}; expected failures in use "
            f"{rows['old_score'].sum():.0f}, corrected {rows['score'].sum():.0f}, real {int(label.sum())}"
        )
    recent = periods["since 2014"]
    members = []
    for column in MEMBER_COLUMNS:
        rank = recent.groupby("as_of_date")[column].rank(ascending=False, method="first")
        members.append(len(found(recent.assign(member=rank), "member", 25)))
    print(f"since 2014, list of 25, each of the five samples alone: {members}")
    last = both[both["as_of_date"] == both["as_of_date"].max()]
    for n in (25, 100):
        same = int(((last["old_rank"] <= n) & (last["score_rank"] <= n)).sum())
        print(f"newest quarter: {same} of {n} places are the same banks")
    print(f"newest quarter: expected failures {last['old_score'].sum():.2f} -> {last['score'].sum():.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
