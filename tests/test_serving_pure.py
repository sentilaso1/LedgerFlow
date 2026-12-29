"""Unit tests for pure serving logic: SQL template parsing/rendering, comparison, and percentiles."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from ledgerflow.serving import schema
from ledgerflow.serving.compare import (
    CheckResult,
    compare_rows,
    idle_colour,
    normalise,
    normalise_rows,
    parse_live_colour,
    percentile,
)
from ledgerflow.serving.trino import snapshot_table


def test_check_colour_and_idle_colour_alternation() -> None:
    assert schema.check_colour("serving_a") == "serving_a"
    assert schema.check_colour("serving_b") == "serving_b"
    for bad in ("serving", "default", "serving_c", "serving_a; DROP DATABASE serving"):
        with pytest.raises(ValueError, match="unknown colour"):
            schema.check_colour(bad)

    assert idle_colour(None) == "serving_a"
    assert idle_colour("serving_a") == "serving_b"
    assert idle_colour("serving_b") == "serving_a"


@pytest.mark.parametrize(
    ("view_sql", "expected"),
    [
        (None, None),
        ("", None),
        ("SELECT * FROM other_db.trades", None),
        ("SELECT * FROM serving_a.trades FINAL", "serving_a"),
        ("SELECT * FROM `serving_b`.`bars_1m_v`", "serving_b"),
        (
            "SELECT dictGetOrDefault('serving_a.dict_company', 'name', tuple(cik), '') "
            "FROM serving_a.sec_facts_latest FINAL",
            "serving_a",
        ),
    ],
)
def test_parse_live_colour(view_sql: str | None, expected: str | None) -> None:
    assert parse_live_colour(view_sql) == expected


def test_sql_string_escapes_special_characters() -> None:
    assert schema.sql_string("plain") == "'plain'"
    assert schema.sql_string("o'hare\\path\n\r\t\0") == "'o\\'hare\\\\path\\n\\r\\t\\0'"


def test_parse_statements_validation() -> None:
    text = (
        "-- leading comment\n"
        "-- name: first_stmt\n"
        "-- comment inside statement\n"
        "SELECT 1;\n\n"
        "-- name: second_stmt\n"
        "SELECT 2\n"
        "  ;\n"
    )
    parsed = schema.parse_statements(text)
    assert parsed == {"first_stmt": "SELECT 1", "second_stmt": "SELECT 2"}

    with pytest.raises(ValueError, match="no named statements"):
        schema.parse_statements("-- only comments\nSELECT 1;")

    with pytest.raises(ValueError, match="duplicate statement name: dup"):
        schema.parse_statements("-- name: dup\nSELECT 1;\n-- name: dup\nSELECT 2;")

    with pytest.raises(ValueError, match="empty statements: blank"):
        schema.parse_statements("-- name: blank\n-- comment only\n")


def test_all_clickhouse_sql_templates_render_and_obey_engine_rules() -> None:
    tables = schema.load_statements(schema.TABLES_FILE)
    dicts = schema.load_statements(schema.DICTIONARIES_FILE)
    loads = schema.load_statements(schema.LOAD_FILE)
    views = schema.load_statements(schema.VIEWS_FILE)

    assert set(tables) >= {
        "trades",
        "bars_1m",
        "bars_1m_mv",
        "bars_1m_v",
        "sec_facts",
        "sec_facts_latest",
        "sec_metric_year",
        "company_annual",
        "company_dim",
        "institution_dim",
    }
    assert set(dicts) == {"dict_company", "dict_institution"}
    assert set(loads) == {
        "trades",
        "sec_facts",
        "sec_facts_latest",
        "sec_metric_year",
        "company_annual",
        "company_dim",
        "institution_dim",
    }
    assert set(views) == {
        "trades",
        "bars_1m",
        "sec_facts",
        "sec_facts_latest",
        "sec_metric_year",
        "company_annual",
        "institutions",
        "sec_facts_as_of",
    }

    for sql in tables.values():
        rendered = schema.render(sql, db="serving_a")
        assert "$" not in rendered
        # ClickHouse rejects Delta and DoubleDelta codecs on Nullable columns.
        for line in rendered.splitlines():
            if "Nullable(" in line:
                assert "Delta" not in line, f"Delta codec on Nullable column: {line}"

    for sql in dicts.values():
        rendered = schema.render(sql, db="serving_b", user="'u'", password="'p'")
        assert "$" not in rendered

    for name, sql in loads.items():
        if name == "sec_metric_year":
            rendered = schema.render(sql, db="serving_a", slices=16, slice=3)
            # CollapsingMergeTree blocks must arrive sorted by the table's sorting key prefix.
            assert "ORDER BY metric, unit, toYear(period_end - 45), cik, concept" in rendered
        elif name == "sec_facts_latest":
            rendered = schema.render(sql, db="serving_a")
        else:
            rendered = schema.render(sql, db="serving_a", snapshot=987654321)
            assert "s3_validate_etag_on_read = 0" in rendered
            assert "iceberg_snapshot_id = 987654321" in rendered
        assert "$" not in rendered

    for name, sql in views.items():
        rendered = schema.render(sql, db="serving_a")
        assert "$" not in rendered
        assert parse_live_colour(rendered) == "serving_a"
        if name == "sec_facts_as_of":
            assert "{as_of:Date}" in rendered

    with pytest.raises(KeyError):
        schema.render(loads["trades"], db="serving_a")


def test_normalise_handles_decimals_dates_timestamps_and_rejects_floats() -> None:
    assert normalise(None) is None
    assert normalise(True) == "true"
    assert normalise(False) == "false"
    assert normalise(0) == "0"
    assert normalise(42) == "42"
    assert normalise(Decimal("123.450000")) == "123.45"
    assert normalise(Decimal("-0.000000")) == "0"
    assert normalise(Decimal("1E+6")) == "1000000"
    assert normalise("123.450000") == "123.45"
    assert normalise("-0.00") == "0"
    assert normalise("0000040545") == "0000040545"
    assert normalise(date(2018, 3, 31)) == "2018-03-31"
    assert normalise(datetime(2026, 12, 22, 16, 14, 4, 120000)) == "2026-12-22 16:14:04.12"
    plus_two = timezone(timedelta(hours=2))
    aware = datetime(2026, 12, 22, 18, 14, 0, tzinfo=plus_two)
    assert normalise(aware) == "2026-12-22 16:14:00"
    assert normalise("2026-12-22T16:14:04.120000") == "2026-12-22 16:14:04.12"

    with pytest.raises(TypeError, match="floating point"):
        normalise(1.25)

    assert normalise_rows([[1, Decimal("2.50"), None]]) == [("1", "2.5", None)]


def test_compare_rows_order_independence_nulls_and_failure_details() -> None:
    expected = [
        ("ETH-USD", 10, Decimal("5.50000000"), None),
        ("BTC-USD", 20, Decimal("1.00000000"), date(2026, 12, 29)),
    ]
    actual = [
        ["BTC-USD", "20", "1", "2026-12-29"],
        ["ETH-USD", "10", "5.5", None],
    ]
    ok_res = compare_rows("totals", expected, actual)
    assert ok_res == CheckResult("totals", True, "2 row(s) equal")
    assert ok_res.line().startswith("OK   totals:")

    empty_fail = compare_rows("empty", [], [])
    assert not empty_fail.ok
    assert "no rows" in empty_fail.detail
    assert empty_fail.line().startswith("FAIL empty:")

    empty_allowed = compare_rows("empty_ok", [], [], require_rows=False)
    assert empty_allowed.ok

    count_diff = compare_rows("counts", [(1,)], [["1"], ["2"]])
    assert not count_diff.ok
    assert "trino=1 clickhouse=2" in count_diff.detail

    val_diff = compare_rows("values", [("BTC-USD", Decimal("10.01"))], [["BTC-USD", "10.02"]])
    assert not val_diff.ok
    assert "1 row(s) differ" in val_diff.detail


def test_percentile_nearest_rank_and_bounds() -> None:
    samples = [10.0, 50.0, 20.0, 40.0, 30.0]
    assert percentile(samples, 50) == 30.0
    assert percentile(samples, 95) == 50.0
    assert percentile([7.5], 50) == 7.5
    assert percentile([1.0, 2.0], 100) == 2.0

    with pytest.raises(ValueError, match="no samples"):
        percentile([], 50)
    for bad in (0, -5, 100.1):
        with pytest.raises(ValueError, match="percent"):
            percentile([1.0], bad)


def test_snapshot_table_validates_identifiers_and_snapshot_id() -> None:
    sql = snapshot_table("marts.fct_crypto_trade", 12345)
    assert re.fullmatch(r"iceberg\.marts\.fct_crypto_trade FOR VERSION AS OF 12345", sql)

    for bad_name in ("marts", "marts.bad-table", "marts.a.b", ""):
        with pytest.raises(ValueError, match="invalid table name"):
            snapshot_table(bad_name, 1)

    for bad_id in (True, False, "123", None):
        with pytest.raises(ValueError, match="snapshot_id"):
            snapshot_table("marts.dim_company", bad_id)  # type: ignore[arg-type]
