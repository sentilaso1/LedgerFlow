"""Credit unions: the NCUA's quarterly call reports and its list of failures.

A quarterly file is a zip of comma-delimited tables with one row per credit union. Names of files and columns change their case over the
years, accounts move from one table to another, and two were replaced in 2022. `read_quarter` hides that.
"""

from __future__ import annotations

import csv
import html
import io
import re
import zipfile
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable

    import pandas as pd

SITE = "https://ncua.gov"
REPORTS_PAGE = f"{SITE}/analysis/credit-union-corporate-call-report-data/quarterly-data"
FAILURES_PAGE = f"{SITE}/support-services/conservatorships-liquidations"
LIST_LAG_DAYS = 90
HORIZON_DAYS = 365
FAILURE_TYPES = ("Involuntary Liquidation", "Merger With NCUA Assistance")
ID_COLUMNS = ("CU_NUMBER", "CU_TYPE", "CU_NAME", "CITY", "STATE")

# What we call it: the accounts that hold it, the first one reported wins.
ACCOUNTS: dict[str, tuple[str, ...]] = {
    "assets": ("010",),
    "deposits": ("018",),
    "loans": ("025B",),
    "allowance_old": ("719",),
    "allowance_cecl": ("AS0048",),
    "late_loans": ("041B",),
    "charge_offs": ("550",),
    "recoveries": ("551",),
    "net_income": ("661A",),
    "net_worth": ("997",),
    "foreclosed": ("798A",),
    "interest_income": ("115",),
    "interest_expense": ("350",),
    "other_income": ("117",),
    "costs": ("671",),
}
FIGURES = (
    "log10_assets", "asset_growth_1y_pct", "equity_to_assets_pct", "noncurrent_assets_to_assets_pct", "noncurrent_loans_to_loans_pct",
    "net_charge_offs_to_loans_pct", "foreclosed_property_to_assets_pct", "roa_pct", "roe_pct", "roa_change_1y_pp", "net_interest_margin_pct",
    "efficiency_ratio_pct", "net_loans_to_deposits_pct",
)  # fmt: skip


def report_links(page: str) -> dict[str, str]:
    """{'202609': url} of every quarterly file on the reports page."""
    found = {}
    for path in re.findall(r'href="(/files/publications/[^"]+\.zip)"', page, re.IGNORECASE):
        if m := re.search(r"(\d{4})-?(03|06|09|12)\.zip$", path, re.IGNORECASE):
            found[m[1] + m[2]] = SITE + path
        elif m := re.search(r"Data(\d\d)(\d\d)Final", path):  # June 2013
            found[f"20{m[2]}{m[1]}"] = SITE + path
    return dict(sorted(found.items()))


def failure_rows(page: str) -> list[dict[str, str]]:
    """Rows of one page of the NCUA's list: day, type, name, city, state (full name)."""
    rows = []
    for row in re.findall(r"(?s)<tr.*?</tr>", page):
        cells = [html.unescape(re.sub(r"\s+", " ", re.sub("<[^>]+>", "", c))).strip() for c in re.findall(r"(?s)<td.*?</td>", row)]
        if len(cells) == 7 and re.fullmatch(r"\d\d/\d\d/\d{4}", cells[1]):
            month, day, year = cells[1].split("/")
            rows.append({"day": f"{year}-{month}-{day}", "type": cells[2], "name": cells[3], "city": cells[4], "state": cells[5]})
    return rows


def read_quarter(path: Path) -> pd.DataFrame:
    """One row per credit union with its name, place and the accounts above; an account the quarter does not have is empty."""
    import pandas as pd

    with zipfile.ZipFile(path) as z:
        files = {Path(n).name.lower(): n for n in z.namelist()}
        wanted = {f"ACCT_{code}": name for name, codes in ACCOUNTS.items() for code in codes}
        frame = pd.read_csv(io.BytesIO(z.read(files["foicu.txt"])), dtype=str, encoding="latin-1")
        frame.columns = [c.strip().upper() for c in frame.columns]
        frame = frame.loc[:, list(ID_COLUMNS)].copy()
        frame["CU_NUMBER"] = frame["CU_NUMBER"].astype(int)
        for lower, name in sorted(files.items()):
            if not re.fullmatch(r"fs220[a-z]?\.txt", lower):
                continue
            header = next(csv.reader([z.open(name).readline().decode("latin-1")]))
            keep = {c: c.strip().upper() for c in header if c.strip().upper() in wanted or c.strip().upper() == "CU_NUMBER"}
            if len(keep) < 2:
                continue
            part = pd.read_csv(io.BytesIO(z.read(name)), usecols=list(keep), encoding="latin-1", low_memory=False).rename(columns=keep)
            part = part.rename(columns=wanted)
            part = part[[c for c in part.columns if c == "CU_NUMBER" or c not in frame.columns]]  # an account can be in two tables
            frame = frame.merge(part.drop_duplicates("CU_NUMBER"), on="CU_NUMBER", how="left")
    for name in ACCOUNTS:
        frame[name] = pd.to_numeric(frame[name], errors="coerce") if name in frame else float("nan")
    frame = frame.rename(columns={c: c.lower() for c in ID_COLUMNS})
    stamp = path.stem[:6]
    frame["report_date"] = pd.Timestamp(int(stamp[:4]), int(stamp[4:]), 1) + pd.offsets.MonthEnd(0)
    return frame


def figures(reports: pd.DataFrame) -> pd.DataFrame:
    """The 13 figures, defined as for banks. Amounts of the year so far are put on a full year."""
    import numpy as np
    import pandas as pd

    r = reports.sort_values(["cu_number", "report_date"]).reset_index(drop=True)
    key = pd.MultiIndex.from_arrays([r["cu_number"], r["report_date"]])
    if key.has_duplicates:
        raise ValueError("a credit union reported twice in a quarter")

    def at(series: pd.Series, when: pd.Series) -> np.ndarray:
        """The value of the same credit union at another report date, empty if it did not report."""
        return pd.Series(series.to_numpy(), index=key).reindex(pd.MultiIndex.from_arrays([r["cu_number"], when])).to_numpy()

    def pct(a: pd.Series | np.ndarray, b: pd.Series | np.ndarray) -> np.ndarray:
        a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
        return np.divide(100 * a, b, out=np.full(len(a), np.nan), where=b > 0)

    day = r["report_date"]
    year_ago = day - pd.offsets.DateOffset(years=1) + pd.offsets.MonthEnd(0)
    last_december = pd.to_datetime((day.dt.year - 1).astype(str) + "-12-31")
    whole_year = 12 / day.dt.month

    def average(name: str) -> pd.Series:
        return (r[name] + pd.Series(at(r[name], last_december)).fillna(r[name])) / 2

    allowance = r["allowance_cecl"].fillna(0) + r["allowance_old"].fillna(0)
    margin = r["interest_income"] - r["interest_expense"]
    out = r.loc[:, ["cu_number", "cu_type", "cu_name", "city", "state", "report_date", "assets", "net_worth", "late_loans"]].copy()
    with np.errstate(divide="ignore", invalid="ignore"):
        # Bank assets are in thousands of dollars, and a model trained on them expects that.
        out["log10_assets"] = np.where(r["assets"] > 0, np.log10(r["assets"] / 1000), np.nan)
    out["asset_growth_1y_pct"] = pct(r["assets"], at(r["assets"], year_ago)) - 100
    out["equity_to_assets_pct"] = pct(r["net_worth"], r["assets"])
    out["noncurrent_assets_to_assets_pct"] = pct(r["late_loans"] + r["foreclosed"].fillna(0), r["assets"])
    out["noncurrent_loans_to_loans_pct"] = pct(r["late_loans"], r["loans"])
    out["net_charge_offs_to_loans_pct"] = pct((r["charge_offs"] - r["recoveries"].fillna(0)) * whole_year, average("loans"))
    out["foreclosed_property_to_assets_pct"] = pct(r["foreclosed"].fillna(0), r["assets"])
    out["roa_pct"] = pct(r["net_income"] * whole_year, average("assets"))
    out["roe_pct"] = pct(r["net_income"] * whole_year, average("net_worth"))
    out["roa_change_1y_pp"] = out["roa_pct"] - at(out["roa_pct"], year_ago)
    out["net_interest_margin_pct"] = pct(margin * whole_year, average("assets"))
    out["efficiency_ratio_pct"] = pct(r["costs"], margin + r["other_income"])
    out["net_loans_to_deposits_pct"] = pct(r["loans"] - allowance, r["deposits"])
    return out


# --- linking the list of failures, which has no charter numbers ---

STATES = {
    "Alabama": "AL", "Alaska": "AK", "Arizona": "AZ", "Arkansas": "AR", "California": "CA", "Colorado": "CO", "Connecticut": "CT", "Delaware": "DE",
    "District of Columbia": "DC", "Florida": "FL", "Georgia": "GA", "Guam": "GU", "Hawaii": "HI", "Idaho": "ID", "Illinois": "IL", "Indiana": "IN",
    "Iowa": "IA", "Kansas": "KS", "Kentucky": "KY", "Louisiana": "LA", "Maine": "ME", "Maryland": "MD", "Massachusetts": "MA", "Michigan": "MI",
    "Minnesota": "MN", "Mississippi": "MS", "Missouri": "MO", "Montana": "MT", "Nebraska": "NE", "Nevada": "NV", "New Hampshire": "NH",
    "New Jersey": "NJ", "New Mexico": "NM", "New York": "NY", "North Carolina": "NC", "North Dakota": "ND", "Ohio": "OH", "Oklahoma": "OK",
    "Oregon": "OR", "Pennsylvania": "PA", "Puerto Rico": "PR", "Rhode Island": "RI", "South Carolina": "SC", "South Dakota": "SD", "Tennessee": "TN",
    "Texas": "TX", "Utah": "UT", "Vermont": "VT", "Virgin Islands": "VI", "Virginia": "VA", "Washington": "WA", "West Virginia": "WV",
    "Wisconsin": "WI", "Wyoming": "WY",
}  # fmt: skip


def plain_name(name: str) -> str:
    text = re.sub(r"[^A-Z0-9 ]+", " ", name.upper().replace("&", " AND ").replace("'", "").replace(".", ""))
    text = re.sub(r"\b(THE|FEDERAL|CREDIT|UNION|FCU|CU|INC)\b", " ", text)
    return " ".join(text.split())


def link_failures(listed: Iterable[dict[str, str]], charters: pd.DataFrame) -> list[dict[str, object]]:
    """Add `cu_number` (or None) and `how` to each row of the list.

    `charters`: one row per charter number and name it ever used: cu_number, cu_name, city, state, last_report.
    """
    by_name: dict[tuple[str, str], dict[int, tuple[str, date]]] = {}
    for c in charters.itertuples(index=False):
        by_name.setdefault((plain_name(str(c.cu_name)), c.state), {})[int(c.cu_number)] = (str(c.city).upper().strip(), c.last_report)
    out = []
    for row in listed:
        day = date.fromisoformat(row["day"])
        found = by_name.get((plain_name(row["name"]), STATES.get(row["state"], row["state"])), {})
        near = {n: city for n, (city, last) in found.items() if timedelta(days=-100) <= day - last <= timedelta(days=460)}
        if len(near) > 1:
            near = {n: city for n, city in near.items() if city == row["city"].upper().strip()} or near
        one = next(iter(near)) if len(near) == 1 else None
        out.append({**row, "cu_number": one, "how": "name and state" if one else f"{len(near)} candidates, {len(found)} of that name"})
    return out
