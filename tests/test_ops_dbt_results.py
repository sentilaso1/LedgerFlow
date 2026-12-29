from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path

import pytest

from ledgerflow.ops.dbt_results import (
    parse_run_results_payload,
    record_dbt_results,
    summarize_dq_results,
)
from ledgerflow.ops.store import DqRecord


class _FakeDqStore:
    def __init__(self) -> None:
        self.dq: dict[tuple[str, str], DqRecord] = {}

    def upsert_dq_results(self, records: Sequence[DqRecord]) -> None:
        for rec in records:
            self.dq[(rec.run_id, rec.node)] = rec

    def rows_for(self, run_id: str) -> list[DqRecord]:
        return [v for (rid, _), v in sorted(self.dq.items()) if rid == run_id]


def test_parse_and_summarize_warn_passes_but_listed_as_non_pass(tmp_path: Path):
    payload = {
        "results": [
            {
                "unique_id": "model.ledgerflow.fct_bank_quarter",
                "status": "success",
                "failures": None,
                "execution_time": 12.5,
                "message": "CREATE TABLE (100 rows)",
            },
            {
                "unique_id": "test.ledgerflow.not_null_fct_bank_quarter_cert",
                "status": "pass",
                "failures": 0,
                "execution_time": 0.2,
                "message": None,
            },
            {
                "unique_id": "test.ledgerflow.assert_fdic_merger_links",
                "status": "warn",
                "failures": 52,
                "execution_time": 0.4,
                "message": "Got 52 results, configured to warn if != 0",
            },
        ]
    }
    path = tmp_path / "run_results.json"
    path.write_text(json.dumps(payload), encoding="utf-8")

    store = _FakeDqStore()
    summary = record_dbt_results("run-1", path, store)  # type: ignore[arg-type]

    assert summary.passed is True
    assert summary.total == 3
    assert summary.counts_by_status == {"pass": 1, "success": 1, "warn": 1}
    assert summary.failing_nodes == []
    assert [n.node for n in summary.non_pass_nodes] == ["test.ledgerflow.assert_fdic_merger_links"]
    assert len(store.rows_for("run-1")) == 3


@pytest.mark.parametrize("bad_status", ["fail", "error", "skipped"])
def test_failing_statuses_fail_summary(bad_status: str):
    records = parse_run_results_payload(
        "run-bad",
        {
            "results": [
                {
                    "unique_id": "model.ledgerflow.dim_institution",
                    "status": "success",
                    "execution_time": 1.0,
                },
                {
                    "unique_id": f"test.ledgerflow.bad_{bad_status}",
                    "status": bad_status,
                    "failures": 3 if bad_status == "fail" else None,
                    "execution_time": 0.1,
                    "message": f"node {bad_status}",
                },
            ]
        },
    )
    summary = summarize_dq_results(records)
    assert summary.passed is False
    assert [n.status for n in summary.failing_nodes] == [bad_status]
    assert [n.status for n in summary.non_pass_nodes] == [bad_status]


def test_retry_is_idempotent_and_updates_in_place(tmp_path: Path):
    path = tmp_path / "run_results.json"
    first = {
        "results": [
            {"unique_id": "test.ledgerflow.t1", "status": "fail", "failures": 2, "execution_time": 0.3}
        ]
    }
    second = {
        "results": [
            {"unique_id": "test.ledgerflow.t1", "status": "pass", "failures": 0, "execution_time": 0.2}
        ]
    }
    store = _FakeDqStore()

    path.write_text(json.dumps(first), encoding="utf-8")
    s1 = record_dbt_results("run-retry", path, store)  # type: ignore[arg-type]
    assert s1.passed is False
    assert len(store.rows_for("run-retry")) == 1

    path.write_text(json.dumps(second), encoding="utf-8")
    s2 = record_dbt_results("run-retry", path, store)  # type: ignore[arg-type]
    assert s2.passed is True
    rows = store.rows_for("run-retry")
    assert len(rows) == 1
    assert rows[0].status == "pass"
    assert rows[0].failures == 0


def test_invalid_payload_rejected():
    with pytest.raises(ValueError):
        parse_run_results_payload("r1", {"not_results": []})
    with pytest.raises(ValueError):
        parse_run_results_payload("r1", {"results": [{"status": "pass"}]})
    with pytest.raises(ValueError):
        parse_run_results_payload("r1", {"results": [{"unique_id": "model.x.y"}]})
