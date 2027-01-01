"""Does the way we list banks work for credit unions? Rules and marks: docs/experiments/2027-01-01-credit-unions.md.

    python scripts/experiments/credit_unions.py link    links the list of failures to charter numbers; uses no figure of any report
    python scripts/experiments/credit_unions.py test    the one run

Needs data/ncua/raw/<yyyymm>.zip, data/ncua/failures.json, and data/open/bank-failures for the model trained on banks.
"""

from __future__ import annotations

import json
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

from ledgerflow import ncua
from ledgerflow.watch.model import (
    ENSEMBLE_SEEDS,
    NEGATIVE_SAMPLE_FRACTION,
    NEGATIVE_SAMPLE_WEIGHT,
    _build_classifier,
)

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "ncua"
# Found by hand, by name and place only: (day, start of the name on the list) -> charter number.
# Not found are seven corporate credit unions, which serve other credit unions and file another report.
BY_HAND: dict[tuple[str, str], int] = {
    ("2022-11-15", "O.F. Toalston"): 6239,
    ("2019-03-29", "CBS Employees"): 14588,
    ("2018-01-30", "St. Elizabeth"): 65232,
    ("2017-03-17", "Florida Conference AME"): 22380,
    ("2015-07-01", "Kolmar NY"): 10450,
    ("2015-02-01", "New Mexico Correctional"): 12633,
    ("2014-08-31", "Macon County School"): 11622,
    ("2014-02-14", "St. Francis Campus"): 63927,
    ("2013-07-01", "PEF"): 12024,
    ("2013-05-23", "Electrical Workers #527"): 15419,
    ("2013-01-07", "New Covenant"): 67220,
    ("2012-12-17", "Olean"): 921,
    ("2012-10-31", "Women"): 21747,
    ("2012-03-31", "H.A.A."): 16195,
    ("2012-02-19", "People for People"): 68406,
    ("2011-06-24", "St. James"): 5329,
    ("2010-09-01", "East Central"): 23563,
    ("2010-04-30", "A.L. Bratcher"): 16523,
    ("2010-04-30", "Bethel"): 14506,
    ("2010-04-30", "St. Paul"): 5049,
    ("2010-04-08", "South End"): 65908,
    ("2009-12-31", "Allied Tube"): 17901,
    ("2009-11-30", "Fairfield County"): 11642,
    ("2009-07-01", "Electric Workers of #601"): 60197,
    ("2009-06-30", "Eastern Financial"): 68486,
}
FIRST_TEST_YEAR, LAST_KNOWN_DAY, LENGTH = 2012, pd.Timestamp("2026-12-31"), 25
HORIZON = pd.Timedelta(days=ncua.HORIZON_DAYS)


def reports() -> pd.DataFrame:
    cache = DATA / "reports.parquet"
    if not cache.exists():
        files = [f for f in sorted((DATA / "raw").glob("*.zip")) if f.stem >= "200703"]
        with ProcessPoolExecutor(6) as pool:
            pd.concat(pool.map(ncua.read_quarter, files), ignore_index=True).to_parquet(cache)
    return pd.read_parquet(cache)


def linked() -> pd.DataFrame:
    r = reports()
    charters = r.groupby(["cu_number", "cu_name", "city", "state"], as_index=False).size()
    charters["last_report"] = charters["cu_number"].map(r.groupby("cu_number")["report_date"].max()).dt.date
    rows = [x for x in json.loads((DATA / "failures.json").read_text()) if x["type"] in ncua.FAILURE_TYPES]
    done = pd.DataFrame(ncua.link_failures(rows, charters))
    for i, x in done.iterrows():
        hit = [n for (day, start), n in BY_HAND.items() if day == x["day"] and x["name"].startswith(start)]
        if hit:
            done.loc[i, ["cu_number", "how"]] = [hit[0], "by hand"]
    done["day"] = pd.to_datetime(done["day"])
    return done


def conserved(r: pd.DataFrame) -> dict[int, pd.Timestamp]:
    """First day under conservatorship, where the name leads to one credit union."""
    names = r.drop_duplicates(["cu_number", "cu_name", "state"])
    of: dict[tuple[str, str], set[int]] = {}
    for c in names.itertuples():
        of.setdefault((ncua.plain_name(c.cu_name), c.state), set()).add(c.cu_number)
    found: dict[int, pd.Timestamp] = {}
    for x in json.loads((DATA / "failures.json").read_text()):
        hit = of.get((ncua.plain_name(x["name"]), ncua.STATES.get(x["state"], "")), set())
        if x["type"] == "Conservatorship" and len(hit) == 1:
            n, day = next(iter(hit)), pd.Timestamp(x["day"])
            found[n] = min(day, found.get(n, day))
    return found


def train(x: np.ndarray, y: np.ndarray, usable: np.ndarray) -> list:
    """The five models of the ensemble, with the sampling of the watchlist model."""
    models = []
    for seed in ENSEMBLE_SEEDS:
        keep = usable & (y | (np.random.default_rng(seed).random(len(y)) < NEGATIVE_SAMPLE_FRACTION))
        models.append(_build_classifier(seed).fit(x[keep], y[keep], sample_weight=np.where(y[keep], 1.0, NEGATIVE_SAMPLE_WEIGHT)))
    return models


def found_by(lists: pd.DataFrame, order: str, n: int) -> set[int]:
    return set(lists.loc[(lists[order] <= n) & lists["fails"], "cu_number"])


def test() -> None:
    fails = linked()
    fail_day = fails.dropna(subset=["cu_number"]).astype({"cu_number": int}).groupby("cu_number")["day"].min()
    f = ncua.figures(reports())
    f["as_of"] = f["report_date"] + pd.Timedelta(days=ncua.LIST_LAG_DAYS)
    f["fail_day"] = f["cu_number"].map(fail_day)
    f = f[f["cu_type"].isin(["1", "2"]) & (f["report_date"] >= "2008-12-01") & ~(f["fail_day"] <= f["as_of"])].reset_index(drop=True)
    f["fails"] = (f["fail_day"] - f["as_of"]) <= HORIZON
    x, y = f[list(ncua.FIGURES)].to_numpy(np.float32), f["fails"].to_numpy()
    f["under_conservatorship"] = f["cu_number"].map(conserved(f)) <= f["as_of"]

    b = pd.read_parquet(ROOT / "data/open/bank-failures/bank_quarters.parquet", columns=["as_of_date", "outcome_known", "failed_within_12m", *ncua.FIGURES])
    b_day, bx = pd.to_datetime(b["as_of_date"]), b[list(ncua.FIGURES)].to_numpy(np.float32)
    by, b_known = b["failed_within_12m"].fillna(False).to_numpy(bool), b["outcome_known"].to_numpy(bool)

    f["own"] = f["bank"] = np.nan
    years = [year for year in sorted(f["as_of"].dt.year.unique()) if year >= FIRST_TEST_YEAR]
    for year in years:
        start, now = pd.Timestamp(year, 1, 1), (f["as_of"].dt.year == year).to_numpy()
        usable = (f["as_of"] + HORIZON < start).to_numpy()
        for name, models in (("own", train(x, y, usable)), ("bank", train(bx, by, b_known & (b_day + HORIZON < start).to_numpy()))):
            f.loc[now, name] = np.mean([m.predict_proba(x[now])[:, 1] for m in models], axis=0)
        print(f"{year}: {usable.sum():,} rows and {y[usable].sum()} failures-times-lists to learn from", flush=True)

    t = f[(f["as_of"].dt.year >= FIRST_TEST_YEAR) & (f["as_of"] + HORIZON <= LAST_KNOWN_DAY)].copy()
    t["late to net worth"] = np.where(t["net_worth"] > 0, t["late_loans"] / t["net_worth"].where(t["net_worth"] > 0), np.inf)
    keys = {"own": -t["own"], "bank": -t["bank"], "lowest net worth": t["equity_to_assets_pct"], "late loans to net worth": -t["late to net worth"], "lowest return": t["roa_pct"]}
    for name, key in keys.items():
        t["key"] = key
        t[f"rank {name}"] = t.sort_values(["as_of", "key", "cu_number"]).groupby("as_of").cumcount() + 1
    first, last = t["as_of"].min(), t["as_of"].max() + HORIZON
    due = fails[(fails["day"] > first) & (fails["day"] <= last)]
    print(f"\nlists {first.date()} to {t['as_of'].max().date()}: {t['as_of'].nunique()}, {len(t):,} rows; failures {len(due)}, not linked {due['cu_number'].isna().sum()}")
    print("linked but on no list:", sorted(set(due["cu_number"].dropna().astype(int)) - set(t.loc[t["fails"], "cu_number"])))
    half = pd.Timestamp("2019-01-01")
    table = []
    for name in keys:
        rank = f"rank {name}"
        got, top = found_by(t, rank, LENGTH), t[t[rank] <= LENGTH]
        free = t[~t["under_conservatorship"]].sort_values(["as_of", rank])
        free["r"] = free.groupby("as_of").cumcount() + 1
        days = fail_day.reindex(sorted(got))
        table.append({"order": name, **{f"top {n}": len(found_by(t, rank, n)) for n in (10, 25, 50, 100)}, "came true %": round(100 * top["fails"].mean(), 1),
                      "before 2019": int((days < half).sum()), "from 2019": int((days >= half).sum()), "no conserved": len(found_by(free, "r", LENGTH))})  # fmt: skip
    print(pd.DataFrame(table).to_string(index=False))
    print("failures before 2019:", int((due["day"] < half).sum()), "from 2019:", int((due["day"] >= half).sum()))
    need, best = len(due) / 2, max(row["top 25"] for row in table[2:])
    own, bank = table[0]["top 25"], table[1]["top 25"]
    print(f"mark 1: {own} of {len(due)}, needed {need} -> {own >= need}\nmark 2: {own}, needed {1.1 * best:.1f} -> {own >= 1.1 * best}\nmark 3: {bank}, needed {best} -> {bank >= best}")
    t.drop(columns="key").to_parquet(DATA / "test_lists.parquet")


if __name__ == "__main__":
    if sys.argv[1:] == ["link"]:
        done = linked()
        print(done["how"].value_counts().to_string())
        print(done[done["cu_number"].isna()][["day", "type", "name", "city", "state", "how"]].to_string())
    elif sys.argv[1:] == ["test"]:
        test()
    else:
        sys.exit(__doc__)
