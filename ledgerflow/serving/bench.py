"""Read-only latency comparison of Trino and ClickHouse, and ClickHouse with and without indexes."""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ledgerflow.serving.client import ClickHouseClient
from ledgerflow.serving.compare import compare_rows, percentile
from ledgerflow.serving.schema import sql_string
from ledgerflow.serving.trino import QueryFn
from ledgerflow.serving.verify import GE_CIK, QUERY_SETTINGS

WARMUPS = 2
# No query result cache, so every run does the work.
BENCH_SETTINGS = {**QUERY_SETTINGS, "use_query_cache": 0, "use_uncompressed_cache": 0}


@dataclass(frozen=True)
class BenchQuery:
    name: str
    trino_sql: str
    clickhouse_sql: str


@dataclass(frozen=True)
class IndexPair:
    """One ClickHouse query run with a feature off (before) and on (after)."""

    name: str
    setting: str
    sql: str


@dataclass(frozen=True)
class Parameters:
    """Literals taken once from the serving data, so that both engines get the same query."""

    product_id: str
    day: str
    trade_id: int
    accession: str


def read_parameters(client: ClickHouseClient) -> Parameters:
    """Sample deterministic filter literals from the live `serving` views."""

    def one(sql: str) -> list[str | None]:
        rows = client.query(sql, BENCH_SETTINGS)
        if not rows or rows[0][0] is None:
            raise RuntimeError("serving views are empty: run `rebuild` first")
        return rows[0]

    # Use *OrNull so empty ClickHouse tables return NULL rather than type defaults ("" or 0).
    product = str(one("SELECT minOrNull(product_id) FROM serving.bars_1m")[0])
    q_prod = sql_string(product)
    day = str(one(f"SELECT toDate(maxOrNull(bar_minute)) FROM serving.bars_1m WHERE product_id = {q_prod}")[0])
    mid = one(
        f"SELECT intDiv(minOrNull(trade_id) + maxOrNull(trade_id), 2) "
        f"FROM serving.trades WHERE product_id = {q_prod}"
    )
    # A trade id in the middle of the range may not exist: take the first one at or after it.
    trade_id = one(
        f"SELECT minOrNull(trade_id) FROM serving.trades "
        f"WHERE product_id = {q_prod} AND trade_id >= {int(str(mid[0]))}"
    )
    accession = one(f"SELECT minOrNull(first_accn) FROM serving.sec_facts WHERE cik = {sql_string(GE_CIK)}")
    return Parameters(product, day, int(str(trade_id[0])), str(accession[0]))


def bench_queries(p: Parameters) -> list[BenchQuery]:
    """Fixed read-only queries comparing Trino `iceberg.published.*` with ClickHouse `serving.*`."""
    product, accession, cik = sql_string(p.product_id), sql_string(p.accession), sql_string(GE_CIK)
    pub = "iceberg.published"
    bar_columns = "bar_minute, open, high, low, close, volume, vwap, trade_count"
    history = "concept, period_start, period_end, value, version_no, known_from"
    top = (
        "SELECT cik, company_name, revenue FROM {} WHERE fiscal_year = 2017 AND revenue IS NOT NULL "
        "AND is_plausible ORDER BY revenue DESC, cik LIMIT 10"
    )
    return [
        BenchQuery(
            "bars of one product and day",
            f"SELECT {bar_columns} FROM {pub}.crypto_bars_1m WHERE product_id = {product} "
            f"AND bar_minute >= TIMESTAMP '{p.day} 00:00:00' "
            f"AND bar_minute < TIMESTAMP '{p.day} 00:00:00' + INTERVAL '1' DAY",
            f"SELECT {bar_columns} FROM serving.bars_1m WHERE product_id = {product} "
            f"AND bar_minute >= toDateTime('{p.day} 00:00:00', 'UTC') "
            f"AND bar_minute < toDateTime('{p.day} 00:00:00', 'UTC') + INTERVAL 1 DAY",
        ),
        BenchQuery(
            "one trade by id",
            f"SELECT trade_id, price, size, notional FROM {pub}.fct_crypto_trade "
            f"WHERE product_id = {product} AND trade_id = {p.trade_id}",
            "SELECT trade_id, price, size, notional FROM serving.trades "
            f"WHERE product_id = {product} AND trade_id = {p.trade_id}",
        ),
        BenchQuery(
            "daily volume per product",
            "SELECT product_id, CAST(trade_time AS date), sum(size), count(*) "
            f"FROM {pub}.fct_crypto_trade GROUP BY 1, 2",
            "SELECT product_id, toDate(trade_time), sum(size), count() FROM serving.trades GROUP BY 1, 2",
        ),
        BenchQuery(
            "net income history of one company",
            f"SELECT {history} FROM {pub}.fct_financial_fact WHERE cik = {cik} AND metric = 'net_income'",
            f"SELECT {history} FROM serving.sec_facts WHERE cik = {cik} AND metric = 'net_income'",
        ),
        BenchQuery(
            "facts of one company as of a date",
            f"SELECT metric, {history} FROM {pub}.fct_financial_fact WHERE cik = {cik} "
            "AND known_from <= DATE '2019-03-31' AND (known_to IS NULL OR DATE '2019-03-31' < known_to)",
            f"SELECT metric, {history} FROM serving.sec_facts_as_of(as_of = '2019-03-31') WHERE cik = {cik}",
        ),
        BenchQuery(
            "current facts of one company",
            f"SELECT concept, unit, period_start, period_end, value FROM {pub}.fct_financial_fact "
            f"WHERE cik = {cik} AND known_to IS NULL",
            f"SELECT concept, unit, period_start, period_end, value FROM serving.sec_facts_latest "
            f"WHERE cik = {cik}",
        ),
        BenchQuery(
            "annual totals per metric and fiscal year",
            "SELECT metric, unit, year(date_add('day', -45, period_end)), sum(value), count(*) "
            f"FROM {pub}.fct_financial_fact WHERE known_to IS NULL AND duration_days BETWEEN 350 AND 380 "
            "GROUP BY 1, 2, 3",
            "SELECT metric, unit, fiscal_year, total_value, fact_count FROM serving.sec_metric_year",
        ),
        BenchQuery(
            "facts first reported by one filing",
            f"SELECT cik, concept, period_end, value FROM {pub}.fct_financial_fact "
            f"WHERE first_accn = {accession}",
            f"SELECT cik, concept, period_end, value FROM serving.sec_facts WHERE first_accn = {accession}",
        ),
        BenchQuery(
            "ten largest companies by revenue",
            top.format(f"{pub}.agg_company_annual"),
            top.format("serving.company_annual"),
        ),
    ]


def index_pairs(p: Parameters) -> list[IndexPair]:
    """ClickHouse queries evaluated with projection or skipping index settings toggled 0 and 1."""
    cik = sql_string(GE_CIK)
    return [
        IndexPair(
            "projection by_company: filter on cik only",
            "optimize_use_projections",
            f"SELECT count(), sum(value) FROM serving.sec_facts WHERE cik = {cik}",
        ),
        IndexPair(
            "projection by_company: filter on metric and cik",
            "optimize_use_projections",
            f"SELECT count(), sum(value) FROM serving.sec_facts WHERE metric = 'revenue' AND cik = {cik}",
        ),
        IndexPair(
            "bloom filter on first_accn",
            "use_skip_indexes",
            f"SELECT count(), sum(value) FROM serving.sec_facts WHERE first_accn = {sql_string(p.accession)}",
        ),
        IndexPair(
            "minmax on known_from",
            "use_skip_indexes",
            "SELECT count(), sum(value) FROM serving.sec_facts WHERE known_from < toDate32('2010-01-01')",
        ),
        IndexPair(
            "minmax on trade_time",
            "use_skip_indexes",
            "SELECT count(), sum(size) FROM serving.trades "
            f"WHERE trade_time >= toDateTime64('{p.day} 00:00:00', 6, 'UTC')",
        ),
    ]


def timed(
    run: Callable[[], Any], runs: int, clock: Callable[[], float] = time.perf_counter
) -> dict[str, Any]:
    """2 warmups, then `runs` measured calls; p50 and p95 in milliseconds and the last result."""
    if runs < 1:
        raise ValueError("runs must be >= 1")
    for _ in range(WARMUPS):
        run()
    samples: list[float] = []
    result: Any = None
    for _ in range(runs):
        started = clock()
        result = run()
        samples.append((clock() - started) * 1000)
    return {
        "p50_ms": round(percentile(samples, 50), 2),
        "p95_ms": round(percentile(samples, 95), 2),
        "result": result,
    }


def run_engines(
    client: ClickHouseClient, trino: QueryFn, query: BenchQuery, runs: int
) -> dict[str, Any]:
    """Measure one query on Trino and ClickHouse and check that both return equal rows."""
    on_trino = timed(lambda: trino(query.trino_sql), runs)
    on_clickhouse = timed(lambda: client.query_with_summary(query.clickhouse_sql, BENCH_SETTINGS), runs)
    rows, summary = on_clickhouse.pop("result")
    check = compare_rows(query.name, on_trino.pop("result"), rows, require_rows=False)
    on_clickhouse["read_rows"] = summary.get("read_rows")
    on_clickhouse["read_bytes"] = summary.get("read_bytes")
    return {
        "name": query.name,
        "rows": len(rows),
        "same_rows": check.ok,
        "difference": None if check.ok else check.detail,
        "trino": on_trino,
        "clickhouse": on_clickhouse,
        "faster": "clickhouse" if on_clickhouse["p50_ms"] < on_trino["p50_ms"] else "trino",
        "sql": {"trino": query.trino_sql, "clickhouse": query.clickhouse_sql},
    }


def run_pair(client: ClickHouseClient, pair: IndexPair, runs: int) -> dict[str, Any]:
    """Measure one ClickHouse query with its projection or skipping index setting off and on."""
    report: dict[str, Any] = {"name": pair.name, "setting": pair.setting, "sql": pair.sql}
    answers = []
    for label, enabled in (("before", 0), ("after", 1)):
        settings: Mapping[str, Any] = {**BENCH_SETTINGS, pair.setting: enabled}
        measured = timed(lambda s=settings: client.query_with_summary(pair.sql, s), runs)
        rows, summary = measured.pop("result")
        answers.append(rows)
        measured["read_rows"] = summary.get("read_rows")
        measured["read_bytes"] = summary.get("read_bytes")
        report[label] = measured
    report["same_rows"] = compare_rows(pair.name, answers[0], answers[1], require_rows=False).ok
    return report


def run_bench(
    client: ClickHouseClient,
    trino: QueryFn,
    runs: int,
    out: Path,
    *,
    context: Mapping[str, Any] | None = None,
    log: Callable[[str], None] = print,
) -> bool:
    """Write the JSON report; False when any two answers differ."""
    parameters = read_parameters(client)
    queries = []
    for query in bench_queries(parameters):
        result = run_engines(client, trino, query, runs)
        queries.append(result)
        log(
            f"  {query.name}: trino p50={result['trino']['p50_ms']}ms p95={result['trino']['p95_ms']}ms "
            f"clickhouse p50={result['clickhouse']['p50_ms']}ms p95={result['clickhouse']['p95_ms']}ms "
            f"same_rows={result['same_rows']}"
        )
    pairs = []
    for pair in index_pairs(parameters):
        result = run_pair(client, pair, runs)
        pairs.append(result)
        log(
            f"  {pair.name}: off p50={result['before']['p50_ms']}ms read_rows={result['before']['read_rows']} "
            f"on p50={result['after']['p50_ms']}ms read_rows={result['after']['read_rows']}"
        )
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "runs": runs,
        "warmups": WARMUPS,
        **(context or {}),
        "queries": queries,
        "index_pairs": pairs,
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    log(f"[bench] wrote {out}")
    return all(item["same_rows"] for item in queries + pairs)
