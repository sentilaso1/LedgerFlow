"""Compare a colour database with Trino at the snapshots it was loaded from."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ledgerflow.serving import schema
from ledgerflow.serving.client import ClickHouseClient
from ledgerflow.serving.compare import CheckResult, compare_rows, parse_live_colour
from ledgerflow.serving.schema import check_colour
from ledgerflow.serving.trino import QueryFn, snapshot_table

TRADES = "marts.fct_crypto_trade"
BARS = "ds.crypto_bars_1m"
FACTS = "marts.fct_financial_fact"
COMPANY_ANNUAL = "marts.agg_company_annual"
COMPANIES = "marts.dim_company"
INSTITUTIONS = "marts.dim_institution"
REQUIRED_TABLES = (TRADES, BARS, FACTS, COMPANY_ANNUAL, COMPANIES, INSTITUTIONS)

GE_CIK = "0000040545"
AS_OF_DATES = ("2018-03-31", "2019-03-31")

# Kept within the 2 GB container budget (1.6 GiB server cap minus resident dictionaries and mark caches).
QUERY_SETTINGS = {
    "max_memory_usage": 1_000_000_000,
    "max_threads": 2,
    "max_bytes_before_external_group_by": 300_000_000,
    "max_bytes_before_external_sort": 300_000_000,
}

_BAR_COLUMNS = (
    "product_id, bar_minute, open, high, low, close, volume, notional, vwap, trade_count, buy_volume, "
    "sell_volume, first_trade_id, last_trade_id"
)
_AS_OF_COLUMNS = "concept, unit, period_start, period_end, value, version_no, known_from"


@dataclass(frozen=True)
class Check:
    name: str
    trino_sql: str
    clickhouse_sql: str


def build_checks(colour: str, snapshots: Mapping[str, int]) -> list[Check]:
    """The fixed list of comparisons. Aggregates everywhere except bars and the GE as-of answers."""
    db = check_colour(colour)
    missing = [name for name in REQUIRED_TABLES if name not in snapshots]
    if missing:
        raise ValueError(f"no snapshot id for: {', '.join(missing)}")
    at = {name: snapshot_table(name, snapshots[name]) for name in REQUIRED_TABLES}

    trade_totals = "SELECT product_id, count(*), sum(size), sum(notional) FROM {} GROUP BY product_id"
    fact_totals = "SELECT count(*), sum(value) FROM {}"
    company_totals = "SELECT count(*), sum(revenue), sum(net_income), sum(total_assets) FROM {}"
    checks = [
        Check(
            "trades count, size and notional per product",
            trade_totals.format(at[TRADES]),
            trade_totals.format(f"{db}.trades FINAL"),
        ),
        Check(
            "bars_1m equals ds.crypto_bars_1m bar by bar",
            f"SELECT {_BAR_COLUMNS} FROM {at[BARS]}",
            f"SELECT {_BAR_COLUMNS} FROM {db}.bars_1m_v",
        ),
        Check(
            "sec_facts count and sum(value)",
            fact_totals.format(at[FACTS]),
            fact_totals.format(f"{db}.sec_facts"),
        ),
        Check(
            "sec_facts_latest equals the current versions",
            f"{fact_totals.format(at[FACTS])} WHERE known_to IS NULL",
            fact_totals.format(f"{db}.sec_facts_latest FINAL"),
        ),
        Check(
            "sec_metric_year equals totals of current annual versions",
            "SELECT metric, unit, year(date_add('day', -45, period_end)), sum(value), count(*) "
            f"FROM {at[FACTS]} WHERE known_to IS NULL AND duration_days BETWEEN 350 AND 380 "
            "GROUP BY 1, 2, 3",
            "SELECT metric, unit, fiscal_year, sum(value * sign), sum(sign) AS facts "
            f"FROM {db}.sec_metric_year GROUP BY metric, unit, fiscal_year HAVING facts != 0",
        ),
        Check(
            "company_annual count and sums",
            company_totals.format(at[COMPANY_ANNUAL]),
            company_totals.format(f"{db}.company_annual"),
        ),
        Check(
            "dict_company keys",
            f"SELECT count(*) FROM {at[COMPANIES]}",
            f"SELECT count() FROM {db}.dict_company",
        ),
        Check(
            "dict_institution keys",
            f"SELECT count(*) FROM {at[INSTITUTIONS]} WHERE is_current",
            f"SELECT count() FROM {db}.dict_institution",
        ),
    ]
    for as_of in AS_OF_DATES:
        known = f"known_from <= DATE '{as_of}' AND (known_to IS NULL OR DATE '{as_of}' < known_to)"
        checks.append(
            Check(
                f"GE FY2017 annual net income as of {as_of}",
                f"SELECT {_AS_OF_COLUMNS} FROM {at[FACTS]} WHERE cik = '{GE_CIK}' "
                "AND metric = 'net_income' AND duration_days BETWEEN 350 AND 380 "
                f"AND year(date_add('day', -45, period_end)) = 2017 AND {known}",
                f"SELECT {_AS_OF_COLUMNS} FROM {db}.sec_facts WHERE cik = '{GE_CIK}' "
                "AND metric = 'net_income' AND duration_days BETWEEN 350 AND 380 "
                f"AND toYear(period_end - 45) = 2017 AND known_from <= toDate32('{as_of}') "
                f"AND (known_to IS NULL OR toDate32('{as_of}') < known_to)",
            )
        )
    return checks


def check_serving_views(client: ClickHouseClient, colour: str) -> CheckResult:
    """Confirm every stable view in `serving` exists and points at `colour`."""
    expected_colour = check_colour(colour)
    expected_views = tuple(schema.load_statements(schema.VIEWS_FILE))
    try:
        rows = client.query("SELECT name, as_select FROM system.tables WHERE database = 'serving'")
    except Exception as exc:
        return CheckResult("serving views target live colour", False, f"query failed: {exc}")
    by_name = {str(row[0]): parse_live_colour(row[1]) for row in rows if row and row[0] is not None}
    bad = [
        f"{name}->{by_name.get(name, 'missing')}"
        for name in expected_views
        if by_name.get(name) != expected_colour
    ]
    if bad:
        return CheckResult(
            "serving views target live colour",
            False,
            f"expected {expected_colour}; mismatch: {', '.join(bad)}",
        )
    return CheckResult(
        "serving views target live colour",
        True,
        f"{len(expected_views)} view(s) point to {expected_colour}",
    )


def verify_colour(
    client: ClickHouseClient, trino: QueryFn, colour: str, snapshots: Mapping[str, int]
) -> list[CheckResult]:
    """Run every check; a query error is a failed check, not an abort."""
    results: list[CheckResult] = []
    for check in build_checks(colour, snapshots):
        try:
            expected = trino(check.trino_sql)
            actual = client.query(check.clickhouse_sql, QUERY_SETTINGS)
            results.append(compare_rows(check.name, expected, actual))
        except Exception as exc:  # any engine error means "not verified"
            results.append(CheckResult(check.name, False, f"query failed: {exc}"))
    return results
