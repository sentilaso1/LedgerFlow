from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from ledgerflow.ops.report import write_run_report
from ledgerflow.ops.store import (
    DqRecord,
    PipelineRun,
    PublicationRecord,
    ReconciliationRecord,
    SlaRecord,
)

T0 = datetime(2026, 12, 29, 10, 0, 0, tzinfo=timezone.utc)
T1 = T0 + timedelta(seconds=85.5)


class _FakeReportStore:
    def __init__(
        self,
        run: PipelineRun | None,
        *,
        dq: list[DqRecord] | None = None,
        recon: list[ReconciliationRecord] | None = None,
        sla: list[SlaRecord] | None = None,
        pubs: list[PublicationRecord] | None = None,
    ) -> None:
        self.run = run
        self.dq = list(dq or [])
        self.recon = list(recon or [])
        self.sla = list(sla or [])
        self.pubs = list(pubs or [])

    def get_run(self, run_id: str) -> PipelineRun | None:
        return self.run if (self.run and self.run.run_id == run_id) else None

    def get_dq_results(self, run_id: str) -> list[DqRecord]:
        del run_id
        return self.dq

    def get_reconciliation_results(self, run_id: str) -> list[ReconciliationRecord]:
        del run_id
        return self.recon

    def get_sla_results(self, run_id: str) -> list[SlaRecord]:
        del run_id
        return self.sla

    def get_run_publications(self, run_id: str) -> list[PublicationRecord]:
        del run_id
        return self.pubs


def test_report_for_successful_published_run(tmp_path: Path):
    run = PipelineRun("run-ok", "fdic", "scheduled", "success", T0, T1, None)
    store = _FakeReportStore(
        run,
        dq=[
            DqRecord("run-ok", "model.ledgerflow.fct_bank_quarter", "model", "success", None, 10.0, "OK"),
            DqRecord("run-ok", "test.ledgerflow.not_null_cert", "test", "pass", 0, 0.5, None),
            DqRecord("run-ok", "test.ledgerflow.merger_warn", "test", "warn", 5, 0.2, "5 warnings"),
        ],
        recon=[
            ReconciliationRecord(
                "run-ok", "financials", 1000, 1000, 1000, 999, 1, 0, "ok", None, T1
            )
        ],
        sla=[
            SlaRecord(
                "run-ok",
                "fdic_financials",
                "last_successful_load",
                T0,
                Decimal("0.0238"),
                Decimal("2400"),
                True,
                T1,
            )
        ],
        pubs=[
            PublicationRecord(
                "run-ok", "fdic", "marts.fct_bank_quarter", 9001, 999, "publish", T1
            )
        ],
    )

    json_path, md_path = write_run_report("run-ok", tmp_path / "reports", store)  # type: ignore[arg-type]
    doc = json.loads(json_path.read_text(encoding="utf-8"))
    md = md_path.read_text(encoding="utf-8")

    assert doc["run"]["status"] == "success"
    assert doc["run"]["duration_seconds"] == pytest.approx(85.5)
    assert doc["dbt"]["counts_by_status"] == {"pass": 1, "success": 1, "warn": 1}
    assert [n["node"] for n in doc["dbt"]["non_pass_nodes"]] == ["test.ledgerflow.merger_warn"]
    assert doc["publication"]["published"] is True
    assert doc["publication"]["why_not"] is None
    assert doc["publication"]["tables"][0]["snapshot_id"] == 9001

    assert "source = bronze = silver + quarantine" in md
    assert "`test.ledgerflow.merger_warn`" in md
    assert "`marts.fct_bank_quarter`" in md
    assert "`9001`" in md


def test_report_for_failed_run_with_dbt_and_reconciliation_failures(tmp_path: Path):
    run = PipelineRun(
        "run-fail",
        "sec",
        "manual",
        "failed",
        T0,
        T1,
        "dbt build exited with status 1",
    )
    store = _FakeReportStore(
        run,
        dq=[
            DqRecord("run-fail", "model.ledgerflow.dim_company", "model", "success", None, 2.0, "OK"),
            DqRecord(
                "run-fail",
                "test.ledgerflow.assert_sec_tie",
                "test",
                "fail",
                12,
                1.5,
                "Got 12 failing rows | check tie",
            ),
            DqRecord(
                "run-fail",
                "model.ledgerflow.company_fundamentals_pit",
                "model",
                "skipped",
                None,
                0.0,
                None,
            ),
        ],
        recon=[
            ReconciliationRecord(
                "run-fail",
                "companyfacts",
                5000,
                5000,
                1000,
                990,
                5,
                -5,
                "failed",
                "silver + quarantine (995) != accountable (1000)",
                T1,
            )
        ],
        sla=[],
        pubs=[],
    )

    json_path, md_path = write_run_report("run-fail", tmp_path, store)  # type: ignore[arg-type]
    doc = json.loads(json_path.read_text(encoding="utf-8"))
    md = md_path.read_text(encoding="utf-8")

    assert doc["run"]["status"] == "failed"
    assert doc["run"]["duration_seconds"] == pytest.approx(85.5)
    assert doc["run"]["error"] == "dbt build exited with status 1"
    assert doc["dbt"]["passed"] is False
    assert {n["status"] for n in doc["dbt"]["non_pass_nodes"]} == {"fail", "skipped"}
    assert doc["publication"]["published"] is False
    assert "test.ledgerflow.assert_sec_tie:fail" in doc["publication"]["why_not"]
    assert "dbt build exited with status 1" in doc["publication"]["why_not"]

    assert "`failed`" in md
    assert "Not published:" in md
    assert "`test.ledgerflow.assert_sec_tie`" in md
    assert "`companyfacts`" in md


def test_report_for_early_ingest_failure_with_no_downstream_rows(tmp_path: Path):
    run = PipelineRun(
        "run-early",
        "macro",
        "scheduled",
        "failed",
        T0,
        T0 + timedelta(seconds=12.0),
        "HTTP 503 from upstream source",
    )
    store = _FakeReportStore(run)

    json_path, md_path = write_run_report("run-early", tmp_path, store)  # type: ignore[arg-type]
    doc = json.loads(json_path.read_text(encoding="utf-8"))
    md = md_path.read_text(encoding="utf-8")

    assert doc["run"]["status"] == "failed"
    assert doc["reconciliation"] == []
    assert doc["dbt"]["total"] == 0
    assert doc["sla"] == []
    assert doc["publication"]["published"] is False
    assert "no dq_results" in doc["publication"]["why_not"]
    assert "HTTP 503 from upstream source" in md
    assert "No reconciliation results recorded for this run." in md

    with pytest.raises(KeyError):
        write_run_report("missing-run", tmp_path, store)  # type: ignore[arg-type]
