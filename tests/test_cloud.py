from __future__ import annotations

from typing import Any

import pytest

from ledgerflow.cloud import push
from ledgerflow.cloud.aws import Athena, AthenaError, billed_usd
from ledgerflow.cloud.verify import QUESTIONS, athena_table, fingerprint_sql, render, verify_refusals


class _FakeAthenaClient:
    def __init__(self, state: str = "SUCCEEDED", reason: str = "", scanned: int = 25_000_000) -> None:
        self.states = ["QUEUED", "RUNNING", state]
        self.reason = reason
        self.scanned = scanned
        self.sql: list[str] = []

    def start_query_execution(self, *, QueryString: str, WorkGroup: str) -> dict[str, str]:
        assert WorkGroup == "ledgerflow"
        self.sql.append(QueryString)
        self.pending = list(self.states)
        return {"QueryExecutionId": "q1"}

    def get_query_execution(self, *, QueryExecutionId: str) -> dict[str, Any]:
        return {
            "QueryExecution": {
                "Status": {"State": self.pending.pop(0), "StateChangeReason": self.reason},
                "Statistics": {"DataScannedInBytes": self.scanned, "TotalExecutionTimeInMillis": 1500},
            }
        }

    def get_paginator(self, _name: str) -> Any:
        header = {"Data": [{"VarCharValue": "a"}, {"VarCharValue": "b"}]}
        pages = [
            {"ResultSet": {"Rows": [header, {"Data": [{"VarCharValue": "1"}, {}]}]}},
            {"ResultSet": {"Rows": [{"Data": [{"VarCharValue": "2"}, {"VarCharValue": "x"}]}]}},
        ]
        return type("P", (), {"paginate": lambda self, **_: pages})()


def test_athena_drops_the_header_keeps_nulls_and_counts_the_cost() -> None:
    athena = Athena(_FakeAthenaClient(), sleep=lambda _: None)
    result = athena.run("SELECT 1")
    assert result.rows == [("1", None), ("2", "x")]
    assert result.seconds == 1.5
    assert athena.usd == pytest.approx(25e6 * 5 / 1e12)


def test_small_queries_are_billed_as_ten_megabytes() -> None:
    assert billed_usd(0) == billed_usd(10_000_000) == pytest.approx(0.00005)


def test_refusal_counts_only_when_access_is_denied() -> None:
    denied = Athena(_FakeAthenaClient("FAILED", "Access denied when writing"), sleep=lambda _: None)
    assert all(check.ok for check in verify_refusals(denied))
    broken = Athena(_FakeAthenaClient("FAILED", "SYNTAX_ERROR: line 1"), sleep=lambda _: None)
    assert not any(check.ok for check in verify_refusals(broken))
    accepted = Athena(_FakeAthenaClient(), sleep=lambda _: None)
    assert not any(check.ok for check in verify_refusals(accepted))
    with pytest.raises(AthenaError):
        denied.run("SELECT 1")


def test_fingerprint_covers_every_column_of_a_wide_table() -> None:
    columns = [(f"c{i}", "double" if i == 0 else "string") for i in range(130)]
    sql = fingerprint_sql(columns, "t")
    assert all(f'"c{i}"' in sql for i in range(130))
    assert 'to_ieee754_64("c0")' in sql
    assert sql.count("concat(") == 3


def test_questions_have_no_table_left_to_fill_in() -> None:
    names = {"marts.fct_bank_quarter", "marts.fct_financial_fact", "marts.agg_company_annual", "ds.crypto_bars_1m"}
    for question in QUESTIONS.values():
        assert "{" not in render(question, {name: athena_table(name) for name in names})


def test_source_column_ids_do_not_reach_the_copy() -> None:
    pa = pytest.importorskip("pyarrow")
    field = pa.field("cik", pa.string(), metadata={"PARQUET:field_id": "16"})
    table = push.without_field_ids(pa.table([pa.array(["1"])], schema=pa.schema([field])))
    assert table.schema.field("cik").metadata is None
    assert table.column("cik").to_pylist() == ["1"]


def test_chunks_keep_every_row_and_respect_the_limit() -> None:
    pa = pytest.importorskip("pyarrow")
    batches = [pa.record_batch({"x": list(range(i, i + 10))}) for i in range(0, 50, 10)]
    parts = list(push.chunks(iter(batches), limit=batches[0].nbytes * 2))
    assert [p.num_rows for p in parts] == [20, 20, 10]
    assert sum((p.column("x").to_pylist() for p in parts), []) == list(range(50))
