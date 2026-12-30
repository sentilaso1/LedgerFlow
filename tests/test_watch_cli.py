"""Unit tests for `python -m ledgerflow.watch` CLI commands (`run` and `check`) with fakes."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("sklearn")
pa = pytest.importorskip("pyarrow")

from ledgerflow.ops.store import PublicationRecord  # noqa: E402
from ledgerflow.watch import model, store  # noqa: E402
from ledgerflow.watch.__main__ import main as watch_main  # noqa: E402


class _FakeOpsStore:
    def __init__(self, snapshots: dict[str, int]) -> None:
        self.snapshots = dict(snapshots)

    def get_current_publications(self) -> dict[str, PublicationRecord]:
        now = datetime(2026, 12, 30, tzinfo=timezone.utc)
        return {
            name: PublicationRecord(
                run_id="run-watch",
                domain="fdic",
                table_name=name,
                snapshot_id=snap,
                row_count=100,
                reason="published",
                published_at=now,
                id=idx + 1,
            )
            for idx, (name, snap) in enumerate(self.snapshots.items())
        }


class _FakeIcebergTable:
    def __init__(self, arrow_table: Any | None = None) -> None:
        self.arrow_table = arrow_table
        self.scans: list[tuple[int | None, tuple[str, ...] | None]] = []

    def overwrite(self, data: Any) -> None:
        self.arrow_table = data

    def scan(
        self,
        *,
        snapshot_id: int | None = None,
        selected_fields: tuple[str, ...] | None = None,
    ) -> Any:
        self.scans.append((snapshot_id, tuple(selected_fields) if selected_fields else None))
        tbl = self.arrow_table
        proj = tbl.select(list(selected_fields)) if (tbl is not None and selected_fields) else tbl

        class _ScanResult:
            def to_arrow(self) -> Any:
                return proj

        return _ScanResult()


class _FakeCatalog:
    def __init__(self, tables: dict[str, _FakeIcebergTable]) -> None:
        self.tables = dict(tables)

    def create_namespace(self, namespace: str) -> None:
        return None

    def load_table(self, name: str) -> _FakeIcebergTable:
        if name not in self.tables:
            raise KeyError(name)
        return self.tables[name]

    def create_table(self, name: str, schema: Any) -> _FakeIcebergTable:
        tbl = _FakeIcebergTable(pa.Table.from_pylist([], schema=schema))
        self.tables[name] = tbl
        return tbl


def _build_fake_lake() -> tuple[_FakeOpsStore, _FakeCatalog]:
    feat_rows: list[dict[str, Any]] = []
    solv_rows: list[dict[str, Any]] = []
    fail_rows: list[dict[str, Any]] = [
        {"cert": 2000, "name": "Failed River Bank", "faildate": date(1999, 11, 1), "restype": "FAILURE"},
        {"cert": 2001, "name": "Failed Oak Bank", "faildate": date(2015, 11, 1), "restype": "FAILURE"},
    ]

    dates = [
        (date(1999, 3, 31), date(1999, 6, 29)),
        (date(2015, 3, 31), date(2015, 6, 29)),
        (date(2016, 3, 31), date(2016, 6, 29)),
    ]
    for repdte, as_of in dates:
        for i in range(16):
            cert = 2000 + i
            failed_12m = (cert == 2000 and as_of.year == 1999) or (cert == 2001 and as_of.year == 2015)
            fdate = (
                date(1999, 11, 1)
                if (cert == 2000 and as_of.year == 1999)
                else (date(2015, 11, 1) if (cert == 2001 and as_of.year == 2015) else None)
            )
            bad = i < 3
            frow: dict[str, Any] = {
                "cert": cert,
                "as_of_date": as_of,
                "feature_report_date": repdte,
                "stalp": "TX",
                "failed_within_12m": failed_12m,
                "label_faildate": fdate,
                "label_cutoff_date": date(2026, 12, 1),
                "label_complete": as_of.year < 2016,
            }
            for col in model.FEATURES:
                frow[col] = -2.0 + 0.1 * i if bad else 6.0 + 0.1 * i
            feat_rows.append(frow)

            bname = (
                "Failed River Bank"
                if cert == 2000
                else ("Failed Oak Bank" if cert == 2001 else f"Operating Bank {cert}")
            )
            solv_rows.append(
                {
                    "cert": cert,
                    "repdte": repdte,
                    "name": bname,
                    "asset": 250_000.0 + i * 10_000.0,
                    "adjusted_equity_to_assets_pct": 1.0 if bad else 9.5,
                    "run_risk_flag": cert == 2005 and as_of.year == 2016,
                    "run_risk_assessable": True,
                }
            )

    ops = _FakeOpsStore(
        {
            store.FEATURES_TABLE: 501,
            store.SOLVENCY_TABLE: 502,
            store.FAILURES_TABLE: 503,
        }
    )
    cat = _FakeCatalog(
        {
            store.FEATURES_TABLE: _FakeIcebergTable(pa.Table.from_pylist(feat_rows)),
            store.SOLVENCY_TABLE: _FakeIcebergTable(pa.Table.from_pylist(solv_rows)),
            store.FAILURES_TABLE: _FakeIcebergTable(pa.Table.from_pylist(fail_rows)),
        }
    )
    return ops, cat


def test_cli_run_check_stale_and_unpublished_exit_codes(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Test `run` outputs, `check` exit 0 when fresh, exit 1 when stale or unpublished."""
    ops, cat = _build_fake_lake()
    out_dir = tmp_path / "private"
    pub_dir = tmp_path / "public"

    # Before `run`, `check` exits 1 because `ds.bank_watch_scores` does not exist yet.
    rc_missing = watch_main(["check"], ops_store=ops, catalog=cat)  # type: ignore[arg-type]
    assert rc_missing == 1
    assert "FAILED:" in capsys.readouterr().err

    # `run` writes table, private HTML + CSV, and public index.html + backtest.json.
    rc_run = watch_main(
        ["run", "--out-dir", str(out_dir), "--public-dir", str(pub_dir)],
        ops_store=ops,  # type: ignore[arg-type]
        catalog=cat,
        now=datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc),
    )
    assert rc_run == 0
    assert store.WATCH_SCORES_TABLE in cat.tables

    priv_html = (out_dir / "watchlist_2016-06-29.html").read_text(encoding="utf-8")
    priv_csv = (out_dir / "watchlist_2016-06-29.csv").read_text(encoding="utf-8")
    pub_html = (pub_dir / "index.html").read_text(encoding="utf-8")
    pub_json_raw = (pub_dir / "backtest.json").read_text(encoding="utf-8")
    pub_doc = json.loads(pub_json_raw)

    assert "Operating Bank 2002" in priv_html
    assert "Operating Bank 2002" in priv_csv
    assert "Operating Bank" not in pub_html
    assert "Operating Bank" not in pub_json_raw
    assert pub_doc["features_snapshot_id"] == 501

    # Snapshot-pinned scans used the exact published snapshot IDs.
    assert cat.tables[store.FEATURES_TABLE].scans[0][0] == 501
    assert cat.tables[store.SOLVENCY_TABLE].scans[0][0] == 502
    assert cat.tables[store.FAILURES_TABLE].scans[0][0] == 503

    # `check` succeeds (exit 0) when snapshot matches 501.
    rc_ok = watch_main(["check"], ops_store=ops, catalog=cat)  # type: ignore[arg-type]
    assert rc_ok == 0

    # Advance published `ds.bank_failure_features` snapshot -> `check` exits 1 (stale).
    ops.snapshots[store.FEATURES_TABLE] = 599
    rc_stale = watch_main(["check"], ops_store=ops, catalog=cat)  # type: ignore[arg-type]
    assert rc_stale == 1
    assert "FAILED:" in capsys.readouterr().err

    # Unpublished table -> `run` prints FAILED: to stderr and exits 1.
    del ops.snapshots[store.SOLVENCY_TABLE]
    rc_unpub = watch_main(
        ["run", "--out-dir", str(out_dir), "--public-dir", str(pub_dir), "--no-write"],
        ops_store=ops,  # type: ignore[arg-type]
        catalog=cat,
    )
    assert rc_unpub == 1
    assert "FAILED:" in capsys.readouterr().err
