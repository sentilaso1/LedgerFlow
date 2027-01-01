"""Data for the public replay page (`docs/demo`): failed banks only, never the name or rank of a bank that did not fail."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledgerflow.watch.backtest import _complete_only, add_simple_rule_ranks
from ledgerflow.watch.report import REPORTING_LAG_DAYS

if TYPE_CHECKING:
    import pandas as pd

HISTORY_DAYS = 3 * 365 + 1  # how long before its failure a bank is followed
LIST_SIZES = (10, 25, 50, 100)
DATA_FILE = "data.json"


def build_payload(scored: pd.DataFrame, failures: pd.DataFrame, as_of: date) -> dict[str, Any]:
    """Quarters with a closed outcome, and the ranks of each failed bank in the three years before it failed.

    `failures` has one row per failure (`cert`, `name`, `faildate`, `restype`); rescues are left out, as in the backtest.
    Each rank row is [quarter index, model, lowest equity, bad assets to equity, hidden-loss flag, failed within 12 months].
    """
    import pandas as pd

    df = add_simple_rule_ranks(_complete_only(scored)).sort_values(["as_of_date", "score_rank"], kind="mergesort")
    days = sorted(df["as_of_date"].unique())
    index = {day: i for i, day in enumerate(days)}
    sizes = df.groupby("as_of_date").size()
    quarters = [
        {
            "date": day.isoformat(),
            "report": (day - timedelta(days=REPORTING_LAG_DAYS)).isoformat(),
            "banks": int(sizes[day]),
        }
        for day in days
    ]

    failed = failures.loc[(failures["restype"] == "FAILURE") & failures["cert"].notna()].copy()
    failed["faildate"] = pd.to_datetime(failed["faildate"]).dt.date
    by_cert = {cert: group for cert, group in df.groupby("cert")}
    banks = []
    for row in failed.sort_values(["faildate", "cert"]).itertuples():
        history = by_cert.get(int(row.cert))
        if history is None:
            continue
        before = history.loc[
            (history["as_of_date"] < row.faildate)
            & (history["as_of_date"] >= row.faildate - timedelta(days=HISTORY_DAYS))
        ]
        if before.empty:
            continue
        last = before.iloc[-1]
        banks.append(
            {
                "name": str(row.name).strip() if pd.notna(row.name) else str(last["name"]).strip(),
                "state": "" if pd.isna(last["stalp"]) else str(last["stalp"]),
                "failed": row.faildate.isoformat(),
                "assets_musd": None if pd.isna(last["asset"]) else round(float(last["asset"]) / 1000),
                "ranks": [
                    [
                        index[r.as_of_date],
                        int(r.score_rank),
                        int(r.low_equity_rank),
                        int(r.high_noncurrent_to_equity_rank),
                        int(r.run_risk_flag),
                        int(r.failed_within_12m),
                    ]
                    for r in before.itertuples()
                ],
            }
        )
    return {"as_of": as_of.isoformat(), "list_sizes": list(LIST_SIZES), "quarters": quarters, "banks": banks}


def period_totals(payload: dict[str, Any], start: int, end: int, n: int) -> tuple[int, int, int, int]:
    """Failed banks of a period and how many each ranking had in its first `n`, counted from the public data alone."""
    years = [int(q["date"][:4]) for q in payload["quarters"]]
    rows = [[r for r in bank["ranks"] if r[5] and start <= years[r[0]] <= end] for bank in payload["banks"]]
    rows = [r for r in rows if r]
    caught = [sum(any(r[column] <= n for r in bank) for bank in rows) for column in (1, 2, 3)]
    return len(rows), caught[0], caught[1], caught[2]


def check_against_backtest(payload: dict[str, Any], published: dict[str, Any]) -> int:
    """The page must add up to `docs/watch/backtest.json`. Returns the number of totals compared."""
    compared = 0
    for era in published["backtest"]["era_top_n"]:
        if era["n"] not in LIST_SIZES:
            continue
        keys = ("failed_banks", "caught", "low_equity_caught", "high_noncurrent_to_equity_caught")
        expected = tuple(era[key] for key in keys)
        actual = period_totals(payload, era["start_year"], era["end_year"], era["n"])
        if actual != expected:
            raise RuntimeError(f"{era['era']}, {era['n']} banks: page {actual}, backtest {expected}")
        compared += 1
    if compared == 0:
        raise RuntimeError("the published backtest has no period to compare with")
    return compared


def write_payload(payload: dict[str, Any], out_dir: Path) -> Path:
    """Compact JSON, one line, LF."""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / DATA_FILE
    path.write_text(json.dumps(payload, separators=(",", ":")) + "\n", encoding="utf-8", newline="\n")
    return path
