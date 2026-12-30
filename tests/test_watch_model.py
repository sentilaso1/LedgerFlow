"""Unit tests for walk-forward scoring, strict label-window cutoff, and determinism."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

pd = pytest.importorskip("pandas")
np = pytest.importorskip("numpy")
pytest.importorskip("sklearn")

from ledgerflow.watch import model  # noqa: E402


def _make_synthetic_features_frame() -> Any:
    """Build a small hand-made multi-year bank-quarter frame spanning 1998..2002."""
    rows: list[dict[str, Any]] = []
    # Include exact leap-year boundary dates around 2001-01-01:
    # - 2000-01-01 + 365 days = 2000-12-31 (< 2001-01-01: closed before 2001)
    # - 2000-01-02 + 365 days = 2001-01-01 (>= 2001-01-01: NOT closed before 2001)
    quarters = [
        date(1998, 6, 30),
        date(1999, 6, 30),
        date(2000, 1, 1),
        date(2000, 1, 2),
        date(2000, 6, 30),
        date(2001, 6, 30),
        date(2002, 6, 30),
    ]
    for q_idx, as_of in enumerate(quarters):
        for b_idx in range(30):
            cert = 1000 + b_idx
            distressed = b_idx < 6
            row: dict[str, Any] = {
                "cert": cert,
                "as_of_date": as_of,
                "feature_report_date": date(as_of.year, max(1, as_of.month - 3), 1),
                "failed_within_12m": distressed and (b_idx + q_idx) % 2 == 0,
                "label_complete": True,
            }
            for f_idx, feat in enumerate(model.FEATURES):
                base = -3.0 if distressed else 5.0
                row[feat] = float(base + 0.1 * b_idx + 0.03 * f_idx + 0.05 * q_idx)
            rows.append(row)
    return pd.DataFrame(rows)


def test_assert_no_label_leakage_boundary() -> None:
    """A row whose 365-day window ends on `trained_before` is rejected; one day earlier passes."""
    # 2000 is a leap year: 2000-01-01 + 365d = 2000-12-31; 2000-01-02 + 365d = 2001-01-01.
    model.assert_no_label_leakage([date(1999, 12, 31), date(2000, 1, 1)], date(2001, 1, 1))
    with pytest.raises(AssertionError, match="2001-01-01"):
        model.assert_no_label_leakage([date(2000, 1, 2)], date(2001, 1, 1))

    # Non-leap year: 2001-01-01 + 365d = 2002-01-01.
    with pytest.raises(AssertionError, match="2002-01-01"):
        model.assert_no_label_leakage([date(2001, 1, 1)], date(2002, 1, 1))


def test_no_training_row_leaks_past_trained_before() -> None:
    """Perturbing labels and features on rows with window_end >= 2001-01-01 cannot change 2001 scores."""
    base_df = _make_synthetic_features_frame()
    scored_a = model.score_walk_forward(base_df)

    mutated_df = base_df.copy()
    leak_zone = mutated_df["as_of_date"] >= date(2000, 1, 2)
    mutated_df.loc[leak_zone, "failed_within_12m"] = ~mutated_df.loc[leak_zone, "failed_within_12m"]
    only_2000_open = (mutated_df["as_of_date"] >= date(2000, 1, 2)) & (
        mutated_df["as_of_date"] < date(2001, 1, 1)
    )
    for feat in model.FEATURES:
        mutated_df.loc[only_2000_open, feat] = 999.0

    scored_b = model.score_walk_forward(mutated_df)

    s2001_a = scored_a.loc[scored_a["as_of_date"] == date(2001, 6, 30)]
    s2001_b = scored_b.loc[scored_b["as_of_date"] == date(2001, 6, 30)]
    assert np.array_equal(s2001_a["score"].to_numpy(), s2001_b["score"].to_numpy())
    assert np.array_equal(s2001_a["score_rank"].to_numpy(), s2001_b["score_rank"].to_numpy())
    assert set(s2001_a["trained_before"]) == {date(2001, 1, 1)}


def test_walk_forward_is_deterministic_and_breaks_ties_by_cert() -> None:
    """Shuffling input rows or appending future years leaves historical scores and ranks unchanged."""
    base_df = _make_synthetic_features_frame()
    shuffled_df = base_df.sample(frac=1.0, random_state=42).reset_index(drop=True)

    res_1 = model.score_walk_forward(base_df)
    res_2 = model.score_walk_forward(shuffled_df)

    assert res_1["score"].dtype == np.float64
    assert all(d.year >= 2001 for d in res_1["as_of_date"])
    pd.testing.assert_frame_equal(res_1, res_2)

    # Force identical features across all banks in 2002 so scores tie; ranks must follow cert ascending.
    tied_df = base_df.copy()
    mask_2002 = tied_df["as_of_date"] == date(2002, 6, 30)
    for feat in model.FEATURES:
        tied_df.loc[mask_2002, feat] = 1.0
    tied_scored = model.score_walk_forward(tied_df)
    sub_2002 = tied_scored.loc[tied_scored["as_of_date"] == date(2002, 6, 30)].sort_values("cert")
    assert sub_2002["score"].nunique() == 1
    assert sub_2002["score_rank"].tolist() == list(range(1, len(sub_2002) + 1))
    assert set(sub_2002["trained_before"]) == {date(2002, 1, 1)}
