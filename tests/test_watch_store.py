"""Unit tests for snapshot input validation, 1:1 solvency join, and `ds.bank_watch_scores` checks."""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")

from ledgerflow.ops.store import PublicationRecord  # noqa: E402
from ledgerflow.watch import model, store  # noqa: E402


class _FakeOpsStore:
    def __init__(self, snapshots: dict[str, int]) -> None:
        self._snapshots = snapshots

    def get_current_publications(self) -> dict[str, PublicationRecord]:
        now = datetime(2026, 12, 30, tzinfo=timezone.utc)
        return {
            name: PublicationRecord(
                run_id="run-1",
                domain="fdic",
                table_name=name,
                snapshot_id=snap,
                row_count=10,
                reason="published",
                published_at=now,
                id=idx + 1,
            )
            for idx, (name, snap) in enumerate(self._snapshots.items())
        }


class _RecordingCatalog:
    def __init__(self) -> None:
        self.writes = 0
        self.last_table: Any = None

    def create_namespace(self, namespace: str) -> None:
        return None

    def load_table(self, name: str) -> Any:
        if self.last_table is None:
            raise KeyError(name)
        return self

    def create_table(self, name: str, schema: Any) -> Any:
        return self

    def overwrite(self, arrow_table: Any) -> None:
        self.writes += 1
        self.last_table = arrow_table

    def scan(self, **kwargs: Any) -> Any:
        table = self.last_table

        class _Scan:
            def to_arrow(self) -> Any:
                return table

        return _Scan()


def _valid_scores_df() -> Any:
    scored = pd.DataFrame(
        [
            {
                "cert": 100,
                "as_of_date": date(2025, 9, 30),
                "feature_report_date": date(2025, 6, 30),
                "score": 0.40,
                "score_rank": 1,
                "run_risk_flag": True,
                "run_risk_assessable": True,
                "trained_before": date(2025, 1, 1),
            },
            {
                "cert": 200,
                "as_of_date": date(2025, 9, 30),
                "feature_report_date": date(2025, 6, 30),
                "score": 0.10,
                "score_rank": 2,
                "run_risk_flag": False,
                "run_risk_assessable": True,
                "trained_before": date(2025, 1, 1),
            },
        ]
    )
    return store.build_watch_scores_frame(
        scored,
        features_snapshot_id=101,
        solvency_snapshot_id=202,
        scored_at=datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
    )


def test_unpublished_table_raises_clear_error() -> None:
    """Missing publication for any required input table raises RuntimeError naming it."""
    ops = _FakeOpsStore(
        {
            "ds.bank_failure_features": 11,
            "marts.fct_bank_failure": 33,
        }
    )
    with pytest.raises(RuntimeError, match="marts.fct_bank_solvency"):
        store.resolve_published_snapshots(ops)  # type: ignore[arg-type]


def test_join_features_and_solvency_validates_one_to_one_and_float32() -> None:
    """Features cast to float32 and duplicate solvency `(cert, repdte)` rows fail 1:1 validation."""
    feat_row: dict[str, Any] = {
        "cert": 100,
        "as_of_date": date(2024, 6, 29),
        "feature_report_date": date(2024, 3, 31),
        "stalp": "NY",
        "failed_within_12m": False,
        "label_faildate": None,
        "label_cutoff_date": date(2026, 12, 1),
        "label_complete": True,
    }
    for col in model.FEATURES:
        feat_row[col] = 1.25
    feat_df = pd.DataFrame([feat_row])

    solv_ok = pd.DataFrame(
        [
            {
                "cert": 100,
                "repdte": date(2024, 3, 31),
                "name": "Empire State Bank",
                "asset": 500_000.0,
                "adjusted_equity_to_assets_pct": 8.5,
                "run_risk_flag": False,
                "run_risk_assessable": True,
            }
        ]
    )
    joined = store.join_features_and_solvency(feat_df, solv_ok)
    assert len(joined) == 1
    assert all(joined[col].dtype == np.float32 for col in model.FEATURES)

    # a ratio of 0 was not reported, unless the bank really has no equity
    for equity, missing in ((1.25, True), (-0.5, False)):
        zero = feat_df.assign(rbc1aaj=0.0, rbcrwaj=0.0, equity_to_assets_pct=equity)
        ratios = store.join_features_and_solvency(zero, solv_ok)[["rbc1aaj", "rbcrwaj"]]
        assert bool(ratios.isna().all(axis=None)) is missing

    solv_dup = pd.concat([solv_ok, solv_ok], ignore_index=True)
    with pytest.raises(pd.errors.MergeError):
        store.join_features_and_solvency(feat_df, solv_dup)


def test_rank_gaps_and_invalid_scores_rejected_before_write() -> None:
    """Rank gaps, duplicate keys, out-of-range scores, and row-count mismatches fail before catalog write."""
    cat = _RecordingCatalog()

    gapped = _valid_scores_df()
    gapped.loc[1, "score_rank"] = 3  # ranks [1, 3] for n=2
    with pytest.raises(ValueError, match="complete 1..2"):
        store.write_watch_scores(gapped, expected_rows=2, catalog=cat)
    assert cat.writes == 0

    out_of_bounds = _valid_scores_df()
    out_of_bounds.loc[0, "score"] = 1.05
    with pytest.raises(ValueError, match=r"\[0, 1\]"):
        store.write_watch_scores(out_of_bounds, expected_rows=2, catalog=cat)
    assert cat.writes == 0

    dup = _valid_scores_df()
    dup.loc[1, "cert"] = 100
    with pytest.raises(ValueError, match="duplicate"):
        store.write_watch_scores(dup, expected_rows=2, catalog=cat)
    assert cat.writes == 0

    with pytest.raises(ValueError, match="row count"):
        store.write_watch_scores(_valid_scores_df(), expected_rows=3, catalog=cat)
    assert cat.writes == 0


def test_write_watch_scores_explicit_arrow_schema_and_readback() -> None:
    """Valid watch scores write once with the explicit PyArrow schema and read back row count."""
    pytest.importorskip("pyarrow")
    cat = _RecordingCatalog()
    df = _valid_scores_df()
    written = store.write_watch_scores(df, expected_rows=2, catalog=cat)
    assert written == 2
    assert cat.writes == 1
    assert cat.last_table.schema == store.watch_scores_arrow_schema()


def test_an_empty_ops_database_is_explained_with_the_command_to_run() -> None:
    class UndefinedTable(Exception):
        sqlstate = "42P01"

    class EmptyStore:
        def get_current_publications(self):
            raise UndefinedTable('relation "ops.current_publications" does not exist')

    with pytest.raises(RuntimeError, match="nothing has been published yet.*ledgerflow.quickstart"):
        store.resolve_published_snapshots(EmptyStore())
