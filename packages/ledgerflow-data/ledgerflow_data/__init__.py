"""US financial data as it was known on any day.

    import ledgerflow_data as lf
    lf.company("GE", on="2018-06-30")          annual figures as an investor knew them that day
    lf.history("GE", "net_income", 2017)       every version of one figure, with the days it was the known one
    lf.all_companies(on="2018-06-30")          one row per company for a backtest, nothing known too early
    lf.bank_quarters(), lf.bank_failures(), lf.credit_union_failures()
    lf.county("Santa Clara", "CA", 2022)       who held the deposits of a county

Files are downloaded once from the release named in files.json, checked against their sha256 and kept in ~/.cache/ledgerflow-data
(or LEDGERFLOW_DATA_DIR). `lf.files()` lists them with their size.
"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import urllib.request
from functools import lru_cache
from pathlib import Path

import pandas as pd

__all__ = ["all_companies", "bank_failures", "bank_quarters", "company", "county", "credit_union_failures", "files", "find_company", "history", "path"]
__version__ = "0.1.0"

_HERE = Path(__file__).parent
_FILES: dict[str, dict] = json.loads((_HERE / "files.json").read_text(encoding="utf-8"))
_TAGS: dict[str, list[str]] = json.loads((_HERE / "tags.json").read_text(encoding="utf-8"))  # best first
_ANNUAL_REPORT = r"^(?:10-K|20-F|40-F)"
_SAME_YEAR_DAYS = 20


def files() -> pd.DataFrame:
    """The files behind the functions: size, address, and whether they are on this computer."""
    rows = [{"file": n, "megabytes": round(f["bytes"] / 1e6, 1), "downloaded": (_folder() / f["sha256"][:12] / n).exists(), "url": f["url"]} for n, f in _FILES.items()]
    return pd.DataFrame(rows).set_index("file")


def _folder() -> Path:
    return Path(os.environ.get("LEDGERFLOW_DATA_DIR") or Path.home() / ".cache" / "ledgerflow-data")


def path(name: str) -> Path:
    """Where `name` is on this computer. Downloads it the first time, and refuses a file that is not the published one."""
    if name not in _FILES:
        raise KeyError(f"no file {name!r}; there are {', '.join(_FILES)}")
    entry = _FILES[name]
    target = _folder() / entry["sha256"][:12] / name  # a new release gets a new folder
    if target.exists():
        return target
    target.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    handle, part = tempfile.mkstemp(dir=target.parent)
    try:
        with os.fdopen(handle, "wb") as out, urllib.request.urlopen(entry["url"], timeout=120) as response:
            while block := response.read(1 << 20):
                digest.update(block)
                out.write(block)
        if digest.hexdigest() != entry["sha256"]:
            raise RuntimeError(f"{name} from {entry['url']} is not the published file. Nothing was kept.")
        os.replace(part, target)
    finally:
        Path(part).unlink(missing_ok=True)
    return target


# --- companies ---


@lru_cache(maxsize=1)
def _companies() -> pd.DataFrame:
    return pd.read_parquet(path("companies.parquet"))


@lru_cache(maxsize=1)
def _versions() -> pd.DataFrame:
    return pd.read_parquet(path("annual_figure_versions.parquet")).set_index("cik", drop=False).sort_index()


def find_company(text: str) -> pd.DataFrame:
    """Companies by number (CIK), ticker or a part of the name. Tickers and names are today's."""
    c, want = _companies(), str(text).strip()
    if want.isdigit():
        return c[c["cik"] == want.zfill(10)]
    exact = c[c["ticker"].str.upper() == want.upper()]
    return exact if len(exact) else c[c["name"].str.contains(want, case=False, regex=False, na=False)]


def _cik(text: str) -> str:
    found = find_company(text)
    if len(found) == 1:
        return found["cik"].iloc[0]
    if found.empty:
        raise LookupError(f"no company {text!r}. Try find_company() with a part of the name.")
    some = ", ".join(f"{r.name} ({r.ticker if isinstance(r.ticker, str) and r.ticker else 'no ticker'}, {r.cik})" for r in found.head(5).itertuples(index=False))
    raise LookupError(f"{len(found)} companies match {text!r}: {some}{' ...' if len(found) > 5 else ''}. Use the ticker or the number.")


def _of_company(text: str) -> pd.DataFrame:
    cik, v = _cik(text), _versions()
    return v.loc[[cik]].reset_index(drop=True) if cik in v.index else v.iloc[0:0].reset_index(drop=True)


def _year_ends(v: pd.DataFrame) -> list[pd.Timestamp]:
    """Year ends named by annual reports; of some a few days apart, the one used most."""
    uses = v.loc[v["form"].str.match(_ANNUAL_REPORT), "period_end"].value_counts().sort_index()
    ends: list[pd.Timestamp] = []
    for day, n in uses.items():
        if ends and (day - ends[-1]).days <= _SAME_YEAR_DAYS:
            if n >= uses[ends[-1]]:
                ends[-1] = day
        else:
            ends.append(day)
    return ends


def _one_per_figure(v: pd.DataFrame) -> pd.DataFrame:
    """Of several tags for a figure take the best, then the latest filing, then the period closest to a year."""
    order = {tag: i for tags in _TAGS.values() for i, tag in enumerate(tags)}
    days = (v["period_end"] - v["period_start"]).dt.days
    v = v.assign(_tag=v["concept"].map(order).fillna(99), _off=(days - 365).abs().fillna(0))
    return v.sort_values(["_tag", "known_from", "_off"], ascending=[True, False, True]).drop_duplicates(["metric", "period_end"])


def company(text: str, on: str | pd.Timestamp | None = None) -> pd.DataFrame:
    """Annual figures of one company as known at the start of the day `on` (default: today), one column per year end.

    A filing counts from the day after it was filed. Empty means not found, never zero. Values that are 500 times another version of
    the same figure are left out.
    """
    day = pd.Timestamp(on) if on is not None else pd.Timestamp.today().normalize()
    v = _of_company(text)
    v = v[(v["known_from"] < day) & ~v["scale_doubtful"]]
    ends = _year_ends(v)  # from reports public on that day only
    v = _one_per_figure(v[(v["known_to"].isna() | (v["known_to"] >= day)) & v["period_end"].isin(ends)])
    table = v.pivot(index="metric", columns="period_end", values="value")
    table.columns = [c.date().isoformat() for c in table.columns]
    return table


def history(text: str, metric: str, year: int) -> pd.DataFrame:
    """Every version of a figure for the year that ended in `year`, oldest first, with the filing it came from."""
    v = _of_company(text)
    if metric not in _TAGS:
        raise KeyError(f"no figure {metric!r}; there are {', '.join(sorted(_TAGS))}")
    ends = [d for d in _year_ends(v) if d.year == year]
    v = v[(v["metric"] == metric) & v["period_end"].isin(ends)].sort_values(["known_from", "concept"])
    number = v["accession_number"].str.replace("-", "", regex=False)
    v = v.assign(filing="https://www.sec.gov/Archives/edgar/data/" + v["cik"].str.lstrip("0") + "/" + number)
    return v[["value", "unit", "known_from", "known_to", "form", "concept", "scale_doubtful", "filing"]].reset_index(drop=True)


def all_companies(on: str | pd.Timestamp, *, keep_implausible: bool = False) -> pd.DataFrame:
    """Every company with the figures known at the last month end on or before `on`, for backtests. One row per company."""
    day = pd.Timestamp(on)
    month_end = day if day.is_month_end else day - pd.offsets.MonthEnd(1)
    frame = pd.read_parquet(path("fundamentals_as_known.parquet"), filters=[("as_of_date", "==", month_end)])
    if frame.empty:
        raise LookupError(f"no figures for {month_end.date()}. The file starts in June 2009 and ends before the day it was published.")
    return frame.reset_index(drop=True) if keep_implausible else frame[~frame["has_implausible_value"]].reset_index(drop=True)


# --- banks, credit unions, counties ---


def bank_quarters(columns: list[str] | None = None, since: str | None = None) -> pd.DataFrame:
    """Bank reports since 1984 with 21 figures and what happened in the next 12 months. 226 MB the first time.

    Use only rows with `outcome_known` to train or test, and never rows of later days than the one you stand on.
    """
    return pd.read_parquet(path("bank_quarters.parquet"), columns=columns, filters=[("as_of_date", ">=", pd.Timestamp(since))] if since else None)


def bank_failures() -> pd.DataFrame:
    """Every US bank failure and assisted sale since 1934 on the FDIC's list."""
    return pd.read_parquet(path("bank_failures.parquet"))


def credit_union_failures() -> pd.DataFrame:
    """Failed credit unions since 2009, with the charter number the NCUA's own list lacks."""
    frame = pd.read_csv(path("credit_union_failures.csv"), parse_dates=["failure_date", "last_report"])
    return frame.astype({"charter_number": "Int64", "assets_last_report_usd": "Int64"})


def county(name: str, state: str, year: int | None = None) -> pd.DataFrame:
    """Banks with offices in a county on June 30, most deposits first; every year since 1994 if `year` is left out.

    `name` can be the five-digit county code. A bank decides where it books a deposit: this is not the money of the residents.
    """
    d = pd.read_parquet(path("deposits.parquet"), filters=[("state", "==", state.upper())])
    wanted = name.strip()
    d = d[d["county_fips"] == wanted] if wanted.isdigit() else d[d["county_name"].astype(str).str.lower() == wanted.lower()]
    d = d if year is None else d[d["year"] == year]
    if d.empty:
        raise LookupError(f"no bank offices for {name!r}, {state}{f' in {year}' if year else ''}. Write the county without the word County.")
    total = d.groupby(["county_fips", "year"], observed=True)["deposits_usd_k"].transform("sum")
    d = d.assign(share_pct=(100 * d["deposits_usd_k"] / total.where(total > 0)).round(2))
    return d.sort_values(["year", "deposits_usd_k"], ascending=[True, False]).reset_index(drop=True)
