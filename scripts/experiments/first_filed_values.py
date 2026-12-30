"""Experiment: how much of the watchlist depends on corrections made after the scoring day?

Method, decision rule and result: docs/experiments/2026-12-30-first-filed-values.md. Needs the core stack and
`pip install -e ".[watch]"`. Run: python scripts/experiments/first_filed_values.py
The first run downloads seven quarterly files from the Chicago Fed (about 200 MB) and keeps the needed fields in data/experiments.
"""

from __future__ import annotations

import io
import urllib.request
import zipfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from ledgerflow.ingest import load_settings
from ledgerflow.ingest.bronze import connect
from ledgerflow.watch import backtest, model, store

CACHE = Path("data/experiments/early_call_reports")
URL = (
    "https://www.chicagofed.org/-/media/others/banking/financial-institution-reports/commercial-bank-data/call{}-zip.zip"
)
QUARTERS = ("0303", "0306", "0309", "0312", "0403", "0406", "0603")
# our field: call report items to add up (RCFD first, RCON for banks without foreign offices)
BALANCE = {
    "asset": ("2170",),
    "eqtot": ("3210",),
    "lnlsnet": ("5369", "B529"),
    "naasset": ("1403", "3507"),
    "p3asset": ("1406", "3505"),
    "ore": ("2150",),
    "sc": ("1754", "1773"),
    "chbal": ("0081", "0071"),
    "rbc1aaj": ("7204",),
    "rbcrwaj": ("7205",),
    "depuninsured": ("5597",),
}
INCOME = {"netinc": "4340", "intinc": "4107", "eintexp": "4073", "nonii": "4079", "nonix": "4093"}
RATIOS = ("rbc1aaj", "rbcrwaj")
MIN_EXACT_SHARE = 0.90
TOP = 25


def early_quarter(quarter: str) -> pd.DataFrame:
    path = CACHE / f"{quarter}.parquet"
    if not path.exists():
        request = urllib.request.Request(URL.format(quarter), headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(request, timeout=200) as response:
            archive = zipfile.ZipFile(io.BytesIO(response.read()))
        raw = pd.read_sas(io.BytesIO(archive.read(archive.namelist()[0])), format="xport")
        raw = raw[raw["RSSD9050"] >= 1]
        none = pd.Series(np.nan, index=raw.index)

        def item(code: str) -> pd.Series:
            return raw.get(f"RCFD{code}", none).combine_first(raw.get(f"RCON{code}", none))

        out = pd.DataFrame({"cert": raw["RSSD9050"].astype("int64")})
        for field, codes in BALANCE.items():
            # A missing part of a sum is zero; a missing single item stays missing.
            out[field] = item(codes[0]) if len(codes) == 1 else sum(item(c).fillna(0) for c in codes)
        out["dep"] = raw["RCON2200"].fillna(0) + raw.get("RCFN2200", none).fillna(0)
        for field, code in INCOME.items():
            out[field] = raw[f"RIAD{code}"]
        out["ntlnls"] = raw["RIAD4635"].fillna(0) - raw["RIAD4605"].fillna(0)
        for field in RATIOS:  # stored as a fraction in some files
            out[field] *= 100 if out[field].median() < 1.5 else 1
        CACHE.mkdir(parents=True, exist_ok=True)
        out.round(6).to_parquet(path)
    frame = pd.read_parquet(path)
    frame["repdte"] = pd.Timestamp(2000 + int(quarter[:2]), int(quarter[2:]), 1) + pd.offsets.MonthEnd(0)
    return frame


def compare(today: pd.DataFrame, early: pd.DataFrame) -> pd.DataFrame:
    """Today's amounts with the early copy next to them; prints the share of banks with the same value."""
    fields = [c for c in early if c not in ("cert", "repdte")]
    today = today.assign(repdte=pd.to_datetime(today["repdte"]))
    today[fields] = today[fields].astype(float)
    both = today.merge(early, on=["cert", "repdte"], suffixes=("", "_early"), validate="one_to_one")
    print(f"\n1. {len(both):,} reports of {both['cert'].nunique():,} banks have an early copy")
    any_change = pd.Series(False, index=both.index)
    for field in fields:
        now, then = both[field], both[f"{field}_early"]
        known = now.notna() & then.notna()
        changed = known & ((now - then).abs() > (0.011 if field in RATIOS else 0.5))
        exact = 1 - changed[known].mean()
        used = exact >= MIN_EXACT_SHARE
        size = ((now - then).abs() / now.abs().where(now != 0))[changed].median()
        note = "" if used else "NOT USED"
        print(f"   {field:13s} same value {100 * exact:6.2f}%  median change when different {100 * size:6.2f}% {note}")
        # Where nothing changed or the early copy is silent, the early value is today's value.
        both[f"{field}_early"] = then.where(changed & used, now)
        any_change |= changed & used
    both["changed"] = any_change
    print(f"   reports with at least one changed field: {100 * any_change.mean():.1f}%")
    return both


def early_features(frame: pd.DataFrame, both: pd.DataFrame) -> pd.DataFrame:
    """The model's features with the early amounts; rows without an early copy keep today's features."""
    keyed = frame.assign(repdte=pd.to_datetime(frame["feature_report_date"])).reset_index()
    rows = keyed[["index", "cert", "repdte", *model.FEATURES]].merge(both[both["changed"]], on=["cert", "repdte"], suffixes=("", "_q"))
    rows = rows.set_index("index")

    def e(field: str) -> pd.Series:
        return rows[f"{field}_early"]

    def pct(top: pd.Series, bottom: pd.Series) -> pd.Series:
        return 100 * top / bottom.where(bottom != 0)

    def scale(now: pd.Series, then: pd.Series) -> pd.Series:
        return (then / now.where(now != 0)).where(now != then, 1.0)

    new = {
        "log10_asset": np.log10(e("asset").where(e("asset") > 0)),
        "asset_growth_1y_pct": (100 + rows["asset_growth_1y_pct"].astype(float)) * scale(rows["asset"], e("asset")) - 100,
        "equity_to_assets_pct": pct(e("eqtot"), e("asset")),
        "rbc1aaj": e("rbc1aaj"),
        "rbcrwaj": e("rbcrwaj"),
        "noncurrent_assets_to_assets_pct": pct(e("naasset"), e("asset")),
        "noncurrent_loans_to_loans_pct": pct(e("naasset"), e("lnlsnet")),
        "ntlnlsr": rows["ntlnlsr"].astype(float) * scale(rows["ntlnls"], e("ntlnls")),
        "ore_to_assets_pct": pct(e("ore"), e("asset")),
        "p3asset_to_assets_pct": pct(e("p3asset"), e("asset")),
        "roa": rows["roa"].astype(float) * scale(rows["netinc"], e("netinc")),
        "roe": rows["roe"].astype(float) * scale(rows["netinc"], e("netinc")) / scale(rows["eqtot"], e("eqtot")),
        "nimy": rows["nimy"].astype(float) * scale(rows["intinc"] - rows["eintexp"], e("intinc") - e("eintexp")),
        "efficiency_ratio_pct": pct(e("nonix"), e("intinc") - e("eintexp") + e("nonii")),
        "net_loans_to_deposits_pct": pct(e("lnlsnet"), e("dep")),
        "coredep_to_assets_pct": rows["coredep_to_assets_pct"].astype(float) / scale(rows["asset"], e("asset")),
        "uninsured_deposits_pct": pct(e("depuninsured"), e("dep")),
        "securities_to_assets_pct": pct(e("sc"), e("asset")),
        "cash_to_assets_pct": pct(e("chbal"), e("asset")),
    }
    new["roa_change_1y"] = rows["roa_change_1y"].astype(float) + new["roa"] - rows["roa"].astype(float)
    out = frame.copy()
    for name in model.FEATURES:
        today = pd.to_numeric(rows[name], errors="coerce").astype(float)
        values = new[name].astype(float).where(new[name].notna(), today)
        out[name] = pd.to_numeric(out[name], errors="coerce").astype(float)
        out.loc[rows.index, name] = values
    return out


def score_year(args: tuple[pd.DataFrame, int]) -> pd.DataFrame:
    frame, year = args
    return model.score_walk_forward(frame, first_year=year)


def rescore(frame: pd.DataFrame, changed: pd.DataFrame) -> pd.DataFrame:
    """Score 2003, 2004 and 2006 on today's and on early features; the training rows are today's in both."""
    years = pd.to_datetime(frame["as_of_date"]).dt.year
    jobs = []
    for year in (2003, 2004, 2006):
        past, current = frame[years < year], years == year
        jobs += [(pd.concat([past, frame[current]]), year), (pd.concat([past, changed[current]]), year)]
    with ProcessPoolExecutor(3) as pool:
        scored = list(pool.map(score_year, jobs))
    return pd.concat(scored[::2]).merge(
        pd.concat(scored[1::2])[["cert", "as_of_date", "score", "score_rank"]],
        on=["cert", "as_of_date"],
        suffixes=("", "_early"),
        validate="one_to_one",
    )


def without_last_report(scored: pd.DataFrame) -> None:
    ranked = backtest.add_simple_rule_ranks(scored)
    dates = pd.to_datetime(ranked["as_of_date"])
    failing = ranked[(dates.dt.year >= 2014) & ranked["failed_within_12m"].astype(bool)].copy()
    last = failing.groupby("cert")["as_of_date"].transform("max")
    print(f"\n3. Failures since 2014: {failing['cert'].nunique()}")
    for label, column in (
        ("model", "score_rank"),
        ("lowest equity", "low_equity_rank"),
        ("noncurrent / equity", "high_noncurrent_to_equity_rank"),
    ):
        listed = failing[failing[column] <= TOP]
        earlier = listed[listed["as_of_date"] < last[listed.index]]
        print(f"   {label:20s} caught {listed['cert'].nunique()}, without the last report {earlier['cert'].nunique()}")
    print(f"   failures with only one report in the window: {(failing.groupby('cert').size() == 1).sum()}")


def main() -> None:
    catalog = connect(load_settings())
    with ProcessPoolExecutor(3) as pool:
        early = pd.concat(pool.map(early_quarter, QUARTERS))
    fields = [c for c in early if c not in ("cert", "repdte")]
    today = catalog.load_table("marts.fct_bank_quarter").scan(selected_fields=("cert", "repdte", *fields)).to_arrow()
    both = compare(today.to_pandas(), early)

    frame = store.load_published_inputs().frame
    frame = frame.sort_values(["as_of_date", "cert"]).reset_index(drop=True)
    both_scored = rescore(frame, early_features(frame, both))
    keys = both.assign(as_of_date=(both["repdte"] + pd.Timedelta(days=90)).dt.date)[["as_of_date"]].drop_duplicates()
    seven = both_scored[both_scored["as_of_date"].isin(set(keys["as_of_date"]))]
    print("\n2. Top 25 with early copies against today's values")
    shared = []
    for day, quarter in seven.groupby("as_of_date"):
        now, then = quarter[quarter["score_rank"] <= TOP], quarter[quarter["score_rank_early"] <= TOP]
        shared.append(len(set(now["cert"]) & set(then["cert"])))
        members = [
            len(set(now["cert"]) & set(quarter.nlargest(TOP, column)["cert"])) for column in model.MEMBER_COLUMNS
        ]
        had_copy = now["cert"].isin(both.loc[both["repdte"] + pd.Timedelta(days=90) == pd.Timestamp(day), "cert"]).sum()
        print(
            f"   {day}: {shared[-1]} of {TOP} shared; {had_copy} have an early copy; "
            f"one model alone shares {min(members)} to {max(members)}"
        )
    failed = seven[seven["failed_within_12m"].astype(bool)]
    print(f"   average shared {np.mean(shared):.1f}; failed banks {failed['cert'].nunique()}, caught today's values "
          f"{failed.loc[failed['score_rank'] <= TOP, 'cert'].nunique()}, early copies "
          f"{failed.loc[failed['score_rank_early'] <= TOP, 'cert'].nunique()}")
    print(failed[["as_of_date", "label_faildate", "score_rank", "score_rank_early"]].to_string(index=False))

    scores = catalog.load_table(store.WATCH_SCORES_TABLE).scan(selected_fields=("cert", "as_of_date", "score", "score_rank"))
    scored = frame.drop(columns=["score", "score_rank"], errors="ignore").merge(
        scores.to_arrow().to_pandas(), on=["cert", "as_of_date"], validate="one_to_one"
    )
    check = seven.merge(scores.to_arrow().to_pandas(), on=["cert", "as_of_date"], suffixes=("", "_stored"))
    print(f"   largest difference to the stored scores: {(check['score'] - check['score_stored']).abs().max():.1e}")
    without_last_report(scored[scored["label_complete"].astype(bool)])


if __name__ == "__main__":
    main()
