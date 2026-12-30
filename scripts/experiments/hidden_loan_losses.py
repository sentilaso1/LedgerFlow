"""Experiment: estimated losses on fixed-rate loans, judged against pass marks fixed in advance.

Method, pass marks and result: docs/experiments/2026-12-30-hidden-loan-losses.md. Needs the core stack and
`pip install -e ".[watch]"`. Run: python scripts/experiments/hidden_loan_losses.py
The first run downloads loan balances from FDIC (about 3 minutes) and keeps them in data/experiments.
"""

from __future__ import annotations

import json
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from ledgerflow.ingest import load_settings
from ledgerflow.ingest.bronze import connect
from ledgerflow.serving.trino import trino_query_fn

CACHE = Path("data/experiments/fdic_loan_maturity.parquet")
# bucket: (duration of 1-4 family loans, duration of other loans, yield curve tenor)
BUCKETS = {"1t3": (1.8, 1.8, "y_2y"), "3t5": (3.5, 3.5, "y_5y"), "5t15": (5.5, 6.0, "y_7y"), "ov15": (7.0, 9.0, "y_10y")}
FIELDS = ["CERT", "REPDTE", "LNLSGR", "NAMEHCR"] + [f"{p}{b.upper()}" for p in ("LNRS", "LNOT") for b in BUCKETS]
CASES = (24735, 57053, 59017, 27332)
# Same first word but a different company, found by reading the matched list.
WRONG_MATCHES = "PEOPLES FIN|FIRST FINANCIAL CORPORATION|First Internet"
CAPITAL_PCT, UNINSURED_PCT = 2, 50


def fetch_quarter(quarter: str) -> list[dict]:
    rows: list[dict] = []
    while True:
        url = (
            f"https://api.fdic.gov/banks/financials?filters=REPDTE:{quarter}&fields={','.join(FIELDS)}"
            f"&sort_by=CERT&sort_order=ASC&limit=10000&offset={len(rows)}"
        )
        with urllib.request.urlopen(url, timeout=60) as response:
            page = json.load(response)
        rows += [item["data"] for item in page["data"]]
        if len(rows) >= page["meta"]["total"]:
            return rows
        if not page["data"]:
            raise RuntimeError(f"{quarter}: short read")


def loan_balances() -> pd.DataFrame:
    if not CACHE.exists():
        quarters = [d.strftime("%Y%m%d") for d in pd.date_range("1997-03-31", "2026-09-30", freq="QE")]
        with ThreadPoolExecutor(4) as pool:
            frame = pd.DataFrame([row for rows in pool.map(fetch_quarter, quarters) for row in rows])
        frame.columns = frame.columns.str.lower()
        CACHE.parent.mkdir(parents=True, exist_ok=True)
        frame.to_parquet(CACHE)
    frame = pd.read_parquet(CACHE)
    frame["repdte"] = pd.to_datetime(frame["repdte"])
    numeric = [c for c in frame if c not in ("repdte", "namehcr")]
    frame[numeric] = frame[numeric].astype(float)
    return frame


def add_loan_loss(loans: pd.DataFrame, curve: pd.DataFrame) -> pd.DataFrame:
    """Balance x duration x rise of the yield above its mean over the 12 previous quarter ends."""
    quarter_ends = pd.date_range("1990-03-31", loans["repdte"].max(), freq="QE")
    yields = curve.reindex(quarter_ends, method="ffill")
    rise = (yields - yields.shift(1).rolling(12).mean()).clip(lower=0) / 100
    total = 0
    for bucket, (family, other, tenor) in BUCKETS.items():
        exposure = loans[f"lnrs{bucket}"].fillna(0) * family + loans[f"lnot{bucket}"].fillna(0) * other
        total = total + exposure * loans["repdte"].map(rise[tenor])
    return loans.assign(loan_loss=total)


def first_word(name: str) -> str:
    return (re.sub(r"[^A-Z0-9 ]", " ", str(name).upper().replace("THE ", "")).split() or [""])[0]


def disclosed_pairs(facts: pd.DataFrame, banks: pd.DataFrame) -> pd.DataFrame:
    """Estimated and disclosed loss per listed bank and year end, both in percent of loans."""
    wide = facts.pivot_table(index=["cik", "period"], columns="concept", values="val", aggfunc="last").reset_index()
    wide = wide.merge(facts.groupby("cik")["entity"].last().reset_index())
    wide["carry"] = wide["LoansAndLeasesReceivableNetReportedAmount"].fillna(
        wide["FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLoss"]
    )
    share = wide["LoansReceivableFairValueDisclosure"] / wide["carry"]
    # Many filers use the tag for a small portfolio only, or report fair value equal to book value.
    wide = wide.assign(share=share)[share.between(0.5, 1.2) & (share != 1) & (wide["carry"] > 1e8)]
    pairs = []
    for _, row in wide.iterrows():
        quarter = banks[banks["repdte"] == pd.Timestamp(row["period"])]
        holder = quarter["namehcr"].where(quarter["namehcr"].fillna("").str.len() > 1, quarter["name"])
        groups = quarter.groupby(holder)[["loan_loss", "lnlsgr"]].sum(min_count=1)
        groups = groups[[first_word(k) == first_word(row["entity"]) for k in groups.index]]
        ratio = groups["lnlsgr"] * 1000 / row["carry"]
        groups = groups[ratio.between(0.95, 1.08)]
        if len(groups):
            best = groups.loc[(ratio[groups.index] - 1.01).abs().idxmin()]
            pairs.append(
                (row["entity"], row["period"], 100 * (1 - row["share"]), 100 * best["loan_loss"] / best["lnlsgr"])
            )
    out = pd.DataFrame(pairs, columns=["entity", "period", "disclosed", "estimated"])
    return out[~out["entity"].str.contains(WRONG_MATCHES)]


def main() -> None:
    catalog = connect(load_settings())
    trino = trino_query_fn()

    def table(name: str, fields: tuple[str, ...]) -> pd.DataFrame:
        return catalog.load_table(name).scan(selected_fields=fields).to_arrow().to_pandas()

    curve = table("marts.fct_yield_curve_daily", ("curve_date", "y_2y", "y_5y", "y_7y", "y_10y"))
    curve = curve.assign(curve_date=pd.to_datetime(curve["curve_date"])).set_index("curve_date").sort_index()
    fields = ("cert", "repdte", "name", "asset", "adjusted_equity", "uninsured_deposits_pct", "run_risk_flag")
    banks = table("marts.fct_bank_solvency", fields)
    banks["repdte"] = pd.to_datetime(banks["repdte"])
    banks[["asset", "adjusted_equity"]] = banks[["asset", "adjusted_equity"]].astype(float)
    banks = banks.merge(add_loan_loss(loan_balances(), curve.astype(float)), on=["cert", "repdte"])

    rows = trino(
        """
        select cik, entity_name, concept, "end", max_by(cast(val as double), filed)
        from iceberg.bronze.sec_companyfacts
        where concept in ('LoansReceivableFairValueDisclosure', 'LoansAndLeasesReceivableNetReportedAmount',
                          'FinancingReceivableExcludingAccruedInterestAfterAllowanceForCreditLoss')
          and unit = 'USD' and "end" in ('2022-12-31', '2023-12-31')
        group by 1, 2, 3, 4
        """
    )
    facts = pd.DataFrame(rows, columns=["cik", "entity", "concept", "period", "val"])
    disclosing = facts.loc[facts["concept"] == "LoansReceivableFairValueDisclosure", "cik"].unique()
    pairs = disclosed_pairs(facts[facts["cik"].isin(disclosing)], banks)
    rank_corr = pairs["disclosed"].rank().corr(pairs["estimated"].rank())
    positive = pairs[pairs["disclosed"] > 0]
    ratio = (positive["estimated"] / positive["disclosed"]).median()
    print(f"1. {len(pairs)} pairs, {pairs['entity'].nunique()} companies: rank corr {rank_corr:.2f}, ratio {ratio:.2f}")

    failures = table("marts.fct_bank_failure", ("cert", "restype", "faildate"))
    failures = failures[(failures["restype"] == "FAILURE") & failures["cert"].notna()]
    banks["failed"] = banks["cert"].map(pd.to_datetime(failures["faildate"]).groupby(failures["cert"]).max())
    banks["usable_from"] = banks["repdte"] + pd.Timedelta(days=90)
    banks = banks[banks["failed"].isna() | (banks["usable_from"] < banks["failed"])]
    banks["left_pct"] = 100 * (banks["adjusted_equity"] - banks["loan_loss"]) / banks["asset"]
    banks["flag"] = (banks["left_pct"] <= CAPITAL_PCT) & (banks["uninsured_deposits_pct"] >= UNINSURED_PCT)
    extra = banks[banks["flag"] & ~banks["run_risk_flag"]]
    recent = extra[extra["repdte"].between("2022-01-01", "2024-12-31")]
    soon = recent["failed"] <= recent["usable_from"] + pd.Timedelta(days=730)
    print("2. extra banks that failed within 24 months:")
    print(recent[soon].sort_values("repdte")[["name", "usable_from", "failed", "left_pct"]].to_string(index=False))
    per_quarter = extra.groupby("repdte")["cert"].nunique()
    print(f"3. most extra flags in one quarter: {per_quarter.max()} ({per_quarter.idxmax().date()})")
    print(per_quarter[per_quarter.index >= "2022"].rename(lambda d: d.date()).to_string())
    print(f"   distinct extra banks 2022 to 2024: {recent['cert'].nunique()}, failed: {recent[soon]['cert'].nunique()}")
    cases = banks[banks["cert"].isin(CASES) & (banks["repdte"] == "2022-09-30")]
    print(cases[["name", "left_pct", "run_risk_flag", "flag"]].round(2).to_string(index=False))
    assert np.isfinite(rank_corr)


if __name__ == "__main__":
    main()
