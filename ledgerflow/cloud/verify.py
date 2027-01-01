"""Prove that Athena sees exactly the published data, and measure what typical questions cost."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ledgerflow.cloud.aws import Athena, AthenaError, billed_usd, database
from ledgerflow.ops.store import PublicationRecord
from ledgerflow.serving.compare import CheckResult, compare_rows, percentile
from ledgerflow.serving.trino import QueryFn, snapshot_table

_CONCAT_LIMIT = 50  # Trino accepts at most 127 arguments in one call


def _text(name: str, iceberg_type: str) -> str:
    """One unambiguous text per value. Floating point values are compared by their bits."""
    column = f'"{name}"'
    if iceberg_type == "double":
        column = f"to_hex(to_ieee754_64({column}))"
    elif iceberg_type == "float":
        column = f"to_hex(to_ieee754_32({column}))"
    return f"coalesce(cast({column} AS varchar), chr(0))"


def fingerprint_sql(columns: Sequence[tuple[str, str]], table: str) -> str:
    """Row count and the exact sum of a 64-bit hash of every full row.

    A changed, missing, repeated or misaligned value changes the sum; the order of rows does not matter.
    """
    texts = [_text(name, kind) for name, kind in columns]
    groups = [
        f"concat({', chr(31), '.join(texts[i : i + _CONCAT_LIMIT])}, chr(31))"
        for i in range(0, len(texts), _CONCAT_LIMIT)
    ]
    row = " || ".join(groups)
    return (
        "SELECT count(*), sum(cast(from_big_endian_64(xxhash64(to_utf8("
        f"{row}))) AS decimal(38, 0))) FROM {table}"
    )


def athena_table(qualified_name: str) -> str:
    schema, _, name = qualified_name.partition(".")
    return f'"{database(schema)}"."{name}"'


def verify_table(
    publication: PublicationRecord, columns: Sequence[tuple[str, str]], trino: QueryFn, athena: Athena
) -> CheckResult:
    """Compare every value of one table."""
    expected = trino(fingerprint_sql(columns, snapshot_table(publication.table_name, publication.snapshot_id)))
    actual = athena.run(fingerprint_sql(columns, athena_table(publication.table_name))).rows
    result = compare_rows(publication.table_name, expected, actual)
    if result.ok:
        detail = f"{expected[0][0]:,} rows x {len(columns)} columns equal"
        return CheckResult(publication.table_name, True, detail)
    return CheckResult(publication.table_name, False, f"trino={expected[0]} athena={actual[0] if actual else None}")


def verify_refusals(athena: Athena) -> list[CheckResult]:
    """The analyst role must not be able to change anything."""
    table = athena_table("marts.fct_bank_failure")
    # The delete must match rows: Athena accepts one that has nothing to write, whatever the rights are.
    attempts = {
        "analyst cannot delete rows": f"DELETE FROM {table} WHERE cert > 0",
        "analyst cannot create a table": f'CREATE TABLE "{database("ds")}"."copy" AS SELECT 1 AS x',
    }
    results = []
    for name, sql in attempts.items():
        try:
            athena.run(sql)
            results.append(CheckResult(name, False, "the statement was accepted"))
        except AthenaError as exc:
            denied = "denied" in str(exc).lower() or "not authorized" in str(exc).lower()
            results.append(CheckResult(name, denied, "refused" if denied else f"failed for another reason: {exc}"))
    return results


# Questions an analyst asks. `{table:x.y}` becomes the published snapshot in Trino and the copy in Athena.
QUESTIONS: dict[str, str] = {
    "total bank assets, every quarter since 1984": (
        "SELECT repdte, count(*), sum(asset) FROM {marts.fct_bank_quarter} GROUP BY repdte"
    ),
    "total bank assets, one year": (
        "SELECT repdte, count(*), sum(asset) FROM {marts.fct_bank_quarter} "
        "WHERE repdte BETWEEN DATE '2025-01-01' AND DATE '2025-12-31' GROUP BY repdte"
    ),
    "General Electric 2017 profit, as known in March 2018": (
        "SELECT period_end, value FROM {marts.fct_financial_fact} WHERE cik = '0000040545' "
        "AND metric = 'net_income' AND duration_days BETWEEN 350 AND 380 "
        "AND year(period_end) = 2017 AND known_from <= DATE '2018-03-31' "
        "AND (known_to IS NULL OR DATE '2018-03-31' < known_to)"
    ),
    "ten largest companies by revenue, 2024": (
        "SELECT cik, company_name, revenue FROM {marts.agg_company_annual} "
        "WHERE fiscal_year = 2024 AND is_plausible AND revenue IS NOT NULL ORDER BY revenue DESC, cik LIMIT 10"
    ),
    "traded value per coin and hour of day": (
        "SELECT product_id, hour(bar_minute), sum(notional) FROM {ds.crypto_bars_1m} "
        "GROUP BY product_id, hour(bar_minute)"
    ),
}


def render(question: str, tables: dict[str, str]) -> str:
    """Fill in table names."""
    for name, reference in tables.items():
        question = question.replace("{" + name + "}", reference)
    return question


def ask(
    publications: dict[str, PublicationRecord], trino: QueryFn, athena: Athena, runs: int
) -> tuple[list[CheckResult], list[dict[str, Any]]]:
    """Run each question `runs` times in Athena and compare the answer with Trino."""
    local = {name: snapshot_table(name, pub.snapshot_id) for name, pub in publications.items()}
    remote = {name: athena_table(name) for name in publications}
    checks, costs = [], []
    for name, question in QUESTIONS.items():
        expected = trino(render(question, local))
        results = [athena.run(render(question, remote)) for _ in range(runs)]
        checks.append(compare_rows(name, expected, results[0].rows))
        seconds = [r.seconds for r in results]
        costs.append(
            {
                "question": name,
                "scanned_mb": round(results[0].scanned_bytes / 1e6, 1),
                "usd_per_1000": round(1000 * billed_usd(results[0].scanned_bytes), 3),
                "seconds_median": percentile(seconds, 50),
                "seconds_max": max(seconds),
                "runs": runs,
            }
        )
    return checks, costs
