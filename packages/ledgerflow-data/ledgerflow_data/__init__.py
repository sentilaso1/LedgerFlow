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

import difflib
import hashlib
import json
import os
import re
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
_STATES = {
    name.replace("-", " "): code
    for name, code in zip(
        "alabama alaska arizona arkansas california colorado connecticut delaware district_of_columbia florida georgia guam hawaii idaho illinois indiana iowa kansas "
        "kentucky louisiana maine maryland massachusetts michigan minnesota mississippi missouri montana nebraska nevada new_hampshire new_jersey new_mexico "
        "new_york north_carolina north_dakota ohio oklahoma oregon pennsylvania puerto_rico rhode_island south_carolina south_dakota tennessee texas utah "
        "vermont virginia washington west_virginia wisconsin wyoming".replace("_", "-").split(),
        "AL AK AZ AR CA CO CT DE DC FL GA GU HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA PR RI SC SD TN TX UT VT VA WA WV WI WY".split(),
        strict=True,
    )
}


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


def _day(value: str | pd.Timestamp) -> pd.Timestamp:
    """A day written as 2018-06-30. Other orders of day and month are refused, because they would be guessed."""
    if isinstance(value, str) and not re.fullmatch(r"\d{4}-\d\d-\d\d", value.strip()) or isinstance(value, (int, float)):
        raise ValueError(f"write the day as '2018-06-30', not {value!r}")
    day = pd.Timestamp(value)
    if day > pd.Timestamp.today():
        raise ValueError(f"{day.date()} is in the future")
    return day


def find_company(text: str) -> pd.DataFrame:
    """Companies by number (CIK), ticker or words of the name, best match first. Tickers and names are today's."""
    c, want = _companies(), str(text).strip()
    if want.isdigit():
        return c[c["cik"] == want.zfill(10)]
    exact = c[c["ticker"].str.upper() == want.upper().replace(".", "-")]
    if len(exact):
        return exact
    at_word = c["name"].str.contains(r"\b" + re.escape(want), case=False, na=False)
    whole = c["name"].str.contains(r"\b" + re.escape(want) + r"(?!\w)", case=False, na=False)
    start = c["name"].str.lower().str.startswith(want.lower())
    order = pd.DataFrame({"start": ~(start & whole), "whole": ~whole, "ticker": c["ticker"].isna(), "name": c["name"].str.len()})
    return c.loc[order[at_word].sort_values(list(order.columns)).index]


def _names(found: pd.DataFrame, n: int = 5) -> str:
    def one(r) -> str:
        return f"{r.name} ({r.ticker if isinstance(r.ticker, str) and r.ticker else 'no ticker'}, {r.cik})"

    return ", ".join(one(r) for r in found.head(n).itertuples(index=False)) + (" ..." if len(found) > n else "")


def _cik(text: str) -> str:
    found, want = find_company(text), str(text).strip()
    is_sure = want.isdigit() or (len(found) and str(found["ticker"].iloc[0]).upper() == want.upper().replace(".", "-"))
    same_name = found[found["name"].str.lower() == want.lower()]
    if len(found) == 1 and is_sure or len(same_name) == 1:
        return (found if is_sure else same_name)["cik"].iloc[0]
    if found.empty:
        raise LookupError(f"no company {text!r}. Try find_company() with a word of the name.")
    raise LookupError(f"{text!r} is not a ticker. Companies with that in the name: {_names(found)}. Use the ticker or the number (CIK).")


def _of_company(text: str) -> pd.DataFrame:
    cik, v = _cik(text), _versions()
    if cik in v.index:
        return v.loc[[cik]].reset_index(drop=True)
    c = _companies()
    name = c.loc[c["cik"] == cik, "name"].iloc[0]
    like = c[c["name"].str.lower().str[:5].eq(name.lower()[:5]) & c["cik"].isin(v.index) & (c["cik"] != cik)]
    other = f" An older company may have them: {_names(like)}." if len(like) else ""
    raise LookupError(f"{name} ({cik}) has no annual figures here. A new holding company starts without a history.{other}")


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
    """Annual figures of one company as known at the start of the day `on` (default: today), one column per year end (text, as
    "2017-12-31": companies end their years on different days).

    A filing counts from the day after it was filed. Empty means not found, never zero. Values that are 500 times another version of
    the same figure are left out. Figures per share and numbers of shares are in the
    shares of their time: a split makes them jump. Balance sheets are only in all_companies().
    """
    day = _day(on) if on is not None else pd.Timestamp.today().normalize()
    v = _of_company(text)
    first = v["known_from"].min()
    v = v[(v["known_from"] < day) & ~v["scale_doubtful"]]
    if v.empty:
        raise LookupError(f"nothing was known of {text!r} on {day.date()}: its first figure here was filed on {first.date()}. The data start in 2009.")
    ends = _year_ends(v)  # from reports public on that day only
    v = _one_per_figure(v[(v["known_to"].isna() | (v["known_to"] >= day)) & v["period_end"].isin(ends)])
    table = v.pivot(index="metric", columns="period_end", values="value")
    table.columns = [c.date().isoformat() for c in table.columns]
    return table


def history(text: str, metric: str, year: int) -> pd.DataFrame:
    """Every version of a figure for the year that ended in `year`, oldest first, with the filing it came from.

    `used_today` marks the one that company() shows now. Rows with another `concept` measure something slightly different.
    """
    if metric not in _TAGS:
        raise KeyError(f"no figure {metric!r}; there are {', '.join(sorted(_TAGS))}")
    v = _of_company(text)
    known = _year_ends(v)
    ends = [d for d in known if d.year == int(year)]
    if not ends:
        raise LookupError(f"no year of {text!r} ended in {year}; there are {known[0].year} to {known[-1].year}" if known else f"no annual report of {text!r} here")
    v = v[(v["metric"] == metric) & v["period_end"].isin(ends)].sort_values(["known_from", "concept"])
    number = v["accession_number"].str.replace("-", "", regex=False)
    now = _one_per_figure(v[v["known_to"].isna() & ~v["scale_doubtful"]]).index
    v = v.assign(used_today=v.index.isin(now), filing="https://www.sec.gov/Archives/edgar/data/" + v["cik"].str.lstrip("0") + "/" + number)
    return v[["value", "unit", "known_from", "known_to", "used_today", "form", "concept", "scale_doubtful", "filing"]].reset_index(drop=True)


def all_companies(on: str | pd.Timestamp, *, keep_implausible: bool = False) -> pd.DataFrame:
    """Every company with the figures known at the last month end on or before `on`, for backtests. The index is the company
    number (CIK), so two days line up.

    A row stays until the company stops filing: look at `fy_period_end` and `days_since_latest_filing` before you trust it. Companies missing
    at a later day were often sold or failed, so dropping them makes a test look better than it was. Ratios of tiny companies are
    extreme (assets of a few hundred dollars give returns of thousands of percent): set a minimum for `total_assets`.
    """
    day = _day(on)
    month_end = day if day.is_month_end else day - pd.offsets.MonthEnd(1)
    frame = pd.read_parquet(path("fundamentals_as_known.parquet"), filters=[("as_of_date", "==", month_end)])
    if frame.empty:
        raise LookupError(f"no figures for {month_end.date()}. The file starts in June 2009 and ends with the last month before it was published.")
    if not keep_implausible:
        frame = frame[~frame["has_implausible_value"]]
    frame = frame.merge(_companies()[["cik", "name", "ticker"]], on="cik", how="left")
    return frame.set_index("cik")[["name", "ticker", *(c for c in frame.columns if c not in ("cik", "name", "ticker"))]]


# --- banks, credit unions, counties ---


def bank_quarters(columns: list[str] | None = None, since: str | None = None) -> pd.DataFrame:
    """Bank reports since 1984 with 21 figures and what happened in the next 12 months. 226 MB the first time.

    `since` counts by `as_of_date`, the day on which the report was public (90 days after `report_date`). Use only rows with `outcome_known` to train
    or test. `log10_assets` is the logarithm of thousands of dollars: 6 means a billion. Ratios are not cut off, so a bank with few
    deposits can have loans of many times its deposits.
    """
    import pyarrow.parquet as pq

    file = path("bank_quarters.parquet")
    have = pq.read_schema(file).names
    if unknown := sorted(set(columns or []) - set(have)):
        raise KeyError(f"no column {', '.join(unknown)}; there are {', '.join(have)}")
    frame = pd.read_parquet(file, columns=columns, filters=[("as_of_date", ">=", _day(since))] if since else None)
    return frame.astype({c: "boolean" for c in ("failed_within_12m", "assisted_within_12m") if c in frame})


def bank_failures() -> pd.DataFrame:
    """Every US bank failure and assisted sale since 1934 on the FDIC's list."""
    return pd.read_parquet(path("bank_failures.parquet")).astype({"cert": "Int64"})


def credit_union_failures() -> pd.DataFrame:
    """Failed credit unions since 2009, with the charter number the NCUA's own list lacks."""
    frame = pd.read_csv(path("credit_union_failures.csv"), parse_dates=["failure_date", "last_report"])
    return frame.astype({"charter_number": "Int64", "assets_last_report_usd": "Int64"})


def county(name: str, state: str, year: int | None = None) -> pd.DataFrame:
    """Banks with offices in a county on June 30, most deposits first; every year since 1994 if `year` is left out.

    `name` can be the five-digit county code. A bank decides where it books a deposit: this is not the money of the residents.
    """
    file, wanted = path("deposits.parquet"), name.strip()
    code = _STATES.get(state.strip().lower(), state.strip().upper())
    d = pd.read_parquet(file, filters=[("state", "==", code)])
    if d.empty:
        raise LookupError(f"no state {state!r}. Write it as 'CA' or 'California'.")
    plain = re.sub(r"\s+(county|parish|borough)$", "", wanted, flags=re.IGNORECASE).lower()
    names = d["county_name"].astype(str)
    d = d[d["county_fips"] == wanted] if wanted.isdigit() else d[names.str.lower() == plain]
    if d.empty:
        near = difflib.get_close_matches(plain, sorted(set(names.str.lower())), n=3, cutoff=0.7)
        raise LookupError(f"no county {name!r} in {code}." + (f" Did you mean {' or '.join(n.title() for n in near)}?" if near else " It must be a county, not a city."))
    first, last = int(d["year"].min()), int(d["year"].max())
    d = d if year is None else d[d["year"] == int(year)]
    if d.empty:
        raise LookupError(f"no bank office in {name}, {code} in {year}; there are years from {first} to {last}")
    total = d.groupby(["county_fips", "year"], observed=True)["deposits_usd_k"].transform("sum")
    d = d.assign(share_pct=(100 * d["deposits_usd_k"] / total.where(total > 0)).round(2))
    return d.sort_values(["year", "deposits_usd_k"], ascending=[True, False]).reset_index(drop=True)
