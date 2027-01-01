"""Checks on the written files alone, read back from disk. A dataset that fails one is not published."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from ledgerflow.opendata.spec import (
    ANNUAL_VERSIONS,
    BANK_FAILURES,
    BANK_QUARTERS,
    COMPANIES,
    FUNDAMENTALS,
    Dataset,
)

if TYPE_CHECKING:
    import pandas as pd

FY_METRICS = {
    "revenue_fy": "revenue",
    "net_income_fy": "net_income",
    "operating_income_fy": "operating_income",
    "operating_cash_flow_fy": "operating_cash_flow",
    "eps_diluted_fy": "eps_diluted",
}


def load(folder: Path, dataset: Dataset) -> dict[str, pd.DataFrame]:
    import pandas as pd

    frames = {}
    for file in dataset.files:
        path = folder / file.name
        frames[file.name] = (
            pd.read_parquet(path) if path.suffix == ".parquet" else pd.read_csv(path, dtype={"cik": str, "sic": str, "fiscal_year_end": str})
        )
    return frames


def _keys(frame: pd.DataFrame, file_name: str, key: tuple[str, ...]) -> list[str]:
    repeated = int(frame.duplicated(list(key)).sum())
    return [f"{file_name}: {repeated} repeated keys"] if repeated else []


def check_banks(quarters: pd.DataFrame, failures: pd.DataFrame) -> list[str]:
    """Labels are worked out again from the failure list, without looking at the label column."""
    import pandas as pd

    problems = _keys(quarters, BANK_QUARTERS.name, BANK_QUARTERS.key)
    day = pd.to_datetime(quarters["as_of_date"])
    report = pd.to_datetime(quarters["report_date"])
    if not ((day - report).dt.days == 90).all():
        problems.append("a row is not dated 90 days after its report")

    failed = failures[(failures["type"] == "FAILURE") & failures["cert"].notna()]
    dates = pd.DataFrame({"cert": failed["cert"].astype("int64"), "fail": pd.to_datetime(failed["failure_date"])})
    rows = pd.DataFrame({"cert": quarters["cert"].astype("int64"), "day": day, "row": range(len(quarters))})
    pairs = rows.merge(dates, on="cert")
    gone = int((pairs["fail"] <= pairs["day"]).sum())
    if gone:
        problems.append(f"{gone} rows are dated after the bank failed")
    within = pairs[(pairs["fail"] > pairs["day"]) & ((pairs["fail"] - pairs["day"]).dt.days <= 365)]
    expected = rows["row"].isin(within["row"]).to_numpy()
    known = quarters["outcome_known"].to_numpy(dtype=bool)
    label = quarters["failed_within_12m"]
    if label[~known].notna().any() or quarters["failure_date"][~known].notna().any():
        problems.append("an outcome is given before it is known")
    wrong = int((label[known].astype(bool).to_numpy() != expected[known]).sum())
    if wrong:
        problems.append(f"{wrong} labels differ from the failure list")

    for name in ("tier1_leverage_pct", "total_risk_based_capital_pct"):
        zeros = int(((quarters[name] == 0) & (quarters["equity_to_assets_pct"] > 0)).sum())
        if zeros:
            problems.append(f"{name}: {zeros} zeros stand for a ratio that was not reported")

    unlabelled = (quarters["split"] == "unlabelled").to_numpy()
    if (unlabelled != ~known).any():
        problems.append("the unlabelled split is not the rows with an unknown outcome")
    train_end = day[quarters["split"] == "train"].max() + pd.Timedelta(days=365)
    if train_end >= day[quarters["split"] == "test"].min():
        problems.append("training outcomes reach into the test period")
    return problems


def check_companies(fundamentals: pd.DataFrame, versions: pd.DataFrame, companies: pd.DataFrame) -> list[str]:
    """Each annual figure must be a version that was public on the day of its row, and no later one."""
    import pandas as pd

    problems = _keys(fundamentals, FUNDAMENTALS.name, FUNDAMENTALS.key)
    problems += _keys(versions, ANNUAL_VERSIONS.name, ANNUAL_VERSIONS.key)
    problems += _keys(companies, COMPANIES.name, COMPANIES.key)
    nameless = set(fundamentals["cik"]) - set(companies["cik"])
    if nameless:
        problems.append(f"{len(nameless)} companies have no row in {COMPANIES.name}")
    for name in ("fy_period_end", "balance_sheet_date", "latest_filed"):
        late = pd.to_datetime(fundamentals[name]) >= pd.to_datetime(fundamentals["as_of_date"])
        if name != "latest_filed":
            late &= ~fundamentals["has_implausible_value"]
        if late.any():
            problems.append(f"{name} is not before as_of_date in {int(late.sum())} rows without a flag")

    proxies = int(versions["form"].str.match(r"(DEF|PRE)[A-Z]? ?14").sum())
    if proxies:
        problems.append(f"{proxies} versions come from proxy statements")

    ordered = versions.sort_values(list(ANNUAL_VERSIONS.key))
    group = [name for name in ANNUAL_VERSIONS.key if name != "version_no"]
    previous = ordered[[*group, "version_no", "known_to", "value"]].shift()
    follows = (ordered[group] == previous[group]).all(axis=1)
    chained = (ordered["known_from"] == previous["known_to"]) & (ordered["version_no"] == previous["version_no"] + 1)
    if (follows & ~chained).any() or (~follows & (ordered["version_no"] != 1)).any():
        problems.append("the versions of a figure do not follow each other")
    if (follows & (ordered["value"] == previous["value"])).any():
        problems.append("two versions in a row have the same value")

    slim = versions[["cik", "metric", "period_end", "value", "known_from", "known_to"]].copy()
    for name in ("period_end", "known_from", "known_to"):
        slim[name] = pd.to_datetime(slim[name])
    one_day = pd.Timedelta(days=1)
    for column, metric in FY_METRICS.items():
        rows = fundamentals.loc[fundamentals[column].notna(), ["cik", "as_of_date", "fy_period_end", column]]
        rows = pd.DataFrame(
            {
                "cik": rows["cik"],
                "day": pd.to_datetime(rows["as_of_date"]),
                "period_end": pd.to_datetime(rows["fy_period_end"]),
                "shown": rows[column],
                "row": range(len(rows)),
            }
        )
        pairs = rows.merge(slim[slim["metric"] == metric], on=["cik", "period_end"])
        visible = (pairs["known_from"] + one_day <= pairs["day"]) & (
            pairs["known_to"].isna() | (pairs["day"] < pairs["known_to"] + one_day)
        )
        good = pairs.loc[visible & (pairs["shown"] == pairs["value"]), "row"].nunique()
        if good != len(rows):
            problems.append(f"{column}: {len(rows) - good} of {len(rows)} figures were not the known value on that day")
    return problems


def check(folder: Path, dataset: Dataset) -> list[str]:
    frames = load(folder, dataset)
    problems = []
    for file in dataset.files:
        expected = [column.name for column in file.columns]
        if list(frames[file.name].columns) != expected:
            problems.append(f"{file.name}: columns differ from the dictionary")
        if frames[file.name].empty:
            problems.append(f"{file.name}: no rows")
    if problems:
        return problems
    if BANK_QUARTERS in dataset.files:
        return check_banks(frames[BANK_QUARTERS.name], frames[BANK_FAILURES.name])
    return check_companies(frames[FUNDAMENTALS.name], frames[ANNUAL_VERSIONS.name], frames[COMPANIES.name])
