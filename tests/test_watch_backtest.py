"""Unit tests for pure backtest metrics computed by hand on small scored frames."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("sklearn")

from ledgerflow.watch import backtest  # noqa: E402


def test_caught_lead_days_and_extra_reviews_computed_by_hand() -> None:
    """Verify caught, caught_pct, reviews, median lead days, and extra_reviews_per_extra_bank."""
    # Two complete quarters in 2015 (4 banks each) plus one incomplete 2026 quarter that must be ignored.
    # Failed banks:
    # - cert 101 fails 2015-09-27: rank 1 on 2015-03-31 (lead 180d) and rank 1 on 2015-06-30 (lead 89d)
    #   -> max lead = 180d.
    # - cert 102 fails 2015-10-17: rank 4 on 2015-03-31 and rank 2 on 2015-06-30 (lead 109d)
    #   -> caught at N=2 with max lead = 109d.
    # - cert 104 fails 2015-12-26: rank 4 in both quarters -> uncaught at N in (1, 2, 3).
    rows: list[dict[str, Any]] = [
        # Quarter 1: 2015-03-31
        {
            "cert": 101,
            "as_of_date": date(2015, 3, 31),
            "score": 0.80,
            "score_rank": 1,
            "failed_within_12m": True,
            "label_faildate": date(2015, 9, 27),
            "label_cutoff_date": date(2026, 12, 1),
            "label_complete": True,
            "equity_to_assets_pct": 2.0,
            "noncurrent_assets_to_assets_pct": 8.0,
        },
        {
            "cert": 103,
            "as_of_date": date(2015, 3, 31),
            "score": 0.30,
            "score_rank": 2,
            "failed_within_12m": False,
            "label_faildate": None,
            "label_cutoff_date": date(2026, 12, 1),
            "label_complete": True,
            "equity_to_assets_pct": 9.0,
            "noncurrent_assets_to_assets_pct": 1.0,
        },
        {
            "cert": 102,
            "as_of_date": date(2015, 3, 31),
            "score": 0.05,
            "score_rank": 4,
            "failed_within_12m": True,
            "label_faildate": date(2015, 10, 17),
            "label_cutoff_date": date(2026, 12, 1),
            "label_complete": True,
            "equity_to_assets_pct": 4.0,
            "noncurrent_assets_to_assets_pct": 5.0,
        },
        {
            "cert": 104,
            "as_of_date": date(2015, 3, 31),
            "score": 0.10,
            "score_rank": 3,
            "failed_within_12m": False,
            "label_faildate": None,
            "label_cutoff_date": date(2026, 12, 1),
            "label_complete": True,
            "equity_to_assets_pct": 11.0,
            "noncurrent_assets_to_assets_pct": 0.2,
        },
        # Quarter 2: 2015-06-30
        {
            "cert": 101,
            "as_of_date": date(2015, 6, 30),
            "score": 0.90,
            "score_rank": 1,
            "failed_within_12m": True,
            "label_faildate": date(2015, 9, 27),
            "label_cutoff_date": date(2026, 12, 1),
            "label_complete": True,
            "equity_to_assets_pct": 1.5,
            "noncurrent_assets_to_assets_pct": 9.0,
        },
        {
            "cert": 102,
            "as_of_date": date(2015, 6, 30),
            "score": 0.60,
            "score_rank": 2,
            "failed_within_12m": True,
            "label_faildate": date(2015, 10, 17),
            "label_cutoff_date": date(2026, 12, 1),
            "label_complete": True,
            "equity_to_assets_pct": 3.0,
            "noncurrent_assets_to_assets_pct": 6.0,
        },
        {
            "cert": 103,
            "as_of_date": date(2015, 6, 30),
            "score": 0.20,
            "score_rank": 3,
            "failed_within_12m": False,
            "label_faildate": None,
            "label_cutoff_date": date(2026, 12, 1),
            "label_complete": True,
            "equity_to_assets_pct": 9.5,
            "noncurrent_assets_to_assets_pct": 1.1,
        },
        {
            "cert": 104,
            "as_of_date": date(2015, 6, 30),
            "score": 0.01,
            "score_rank": 4,
            "failed_within_12m": True,
            "label_faildate": date(2015, 12, 26),
            "label_cutoff_date": date(2026, 12, 1),
            "label_complete": True,
            "equity_to_assets_pct": 10.5,
            "noncurrent_assets_to_assets_pct": 0.3,
        },
        # Incomplete quarter: must be excluded from every backtest metric
        {
            "cert": 999,
            "as_of_date": date(2026, 6, 30),
            "score": 0.99,
            "score_rank": 1,
            "failed_within_12m": True,
            "label_faildate": date(2026, 8, 1),
            "label_cutoff_date": date(2026, 12, 1),
            "label_complete": False,
            "equity_to_assets_pct": -1.0,
            "noncurrent_assets_to_assets_pct": 20.0,
        },
    ]
    df = pd.DataFrame(rows)
    era_rows = backtest.compute_era_top_n(df, top_ns=(1, 2, 3))
    assert len(era_rows) == 3

    r1, r2, r3 = era_rows
    assert r1.era == "2014-2015"
    assert (r1.quarters, r1.failed_banks, r1.caught, r1.reviews) == (2, 3, 1, 2)
    assert r1.caught_pct == pytest.approx(100.0 / 3.0)
    assert r1.median_lead_days == pytest.approx(180.0)
    assert r1.extra_reviews_per_extra_bank is None

    assert (r2.caught, r2.reviews, r2.distinct_banks_flagged) == (2, 4, 3)
    assert r2.median_lead_days == pytest.approx((180.0 + 109.0) / 2.0)
    assert r2.extra_reviews_per_extra_bank == pytest.approx(2.0)
    assert r2.low_equity_caught == 2
    assert r2.high_noncurrent_to_equity_caught == 2

    assert (r3.caught, r3.reviews) == (2, 6)
    assert r3.extra_reviews_per_extra_bank is None


def test_simple_rule_ranking_clamps_nonpositive_equity_and_handles_nulls() -> None:
    """Equity <= 0 is treated as 0.01 in noncurrent/equity, ties break by cert, and NaN ranks last."""
    df = pd.DataFrame(
        [
            {
                "cert": 20,
                "as_of_date": date(2020, 3, 31),
                "equity_to_assets_pct": -2.0,
                "noncurrent_assets_to_assets_pct": 2.0,  # 2.0 / 0.01 = 200
            },
            {
                "cert": 10,
                "as_of_date": date(2020, 3, 31),
                "equity_to_assets_pct": 0.0,
                "noncurrent_assets_to_assets_pct": 3.0,  # 3.0 / 0.01 = 300 (highest!)
            },
            {
                "cert": 30,
                "as_of_date": date(2020, 3, 31),
                "equity_to_assets_pct": 0.0,
                "noncurrent_assets_to_assets_pct": 3.0,  # tie with cert 10 -> cert 10 wins
            },
            {
                "cert": 5,
                "as_of_date": date(2020, 3, 31),
                "equity_to_assets_pct": None,
                "noncurrent_assets_to_assets_pct": None,  # nulls rank last
            },
        ]
    )
    ranked = backtest.add_simple_rule_ranks(df).set_index("cert")
    assert ranked.loc[20, "low_equity_rank"] == 1
    assert ranked.loc[10, "low_equity_rank"] == 2
    assert ranked.loc[30, "low_equity_rank"] == 3
    assert ranked.loc[5, "low_equity_rank"] == 4

    assert ranked.loc[10, "high_noncurrent_to_equity_rank"] == 1
    assert ranked.loc[30, "high_noncurrent_to_equity_rank"] == 2
    assert ranked.loc[20, "high_noncurrent_to_equity_rank"] == 3
    assert ranked.loc[5, "high_noncurrent_to_equity_rank"] == 4


def test_run_risk_24m_cutoff_case_studies_bands_and_missed_list() -> None:
    """Check 24m window gating, case study first flag date, score bands, and missed failures."""
    cutoff = date(2025, 6, 30)
    df = pd.DataFrame(
        [
            # 2022 quarter (2022-06-30 + 730d = 2024-06-29 <= 2025-06-30 -> 24m closed!)
            # Cert 24735 flagged here (>12m before 2023-08-01 failure, within 24m).
            {
                "cert": 24735,
                "name": "Silicon Valley Bank",
                "stalp": "CA",
                "as_of_date": date(2022, 6, 30),
                "score": 0.0,
                "score_rank": 40,
                "failed_within_12m": False,
                "failed_within_24m": True,
                "label_faildate": None,
                "label_cutoff_date": cutoff,
                "label_complete": True,
                "equity_to_assets_pct": 7.5,
                "adjusted_equity_to_assets_pct": -1.2,
                "uninsured_deposits_pct": 88.0,
                "noncurrent_assets_to_assets_pct": 0.1,
                "roa": 1.1,
                "run_risk_flag": True,
                "run_risk_assessable": True,
            },
            # 2023 quarter (last quarter before 2023-08-01 failure for cert 24735)
            {
                "cert": 24735,
                "name": "Silicon Valley Bank",
                "stalp": "CA",
                "as_of_date": date(2023, 3, 31),
                "score": 0.01,
                "score_rank": 35,
                "failed_within_12m": True,
                "failed_within_24m": True,
                "label_faildate": date(2023, 8, 1),
                "label_cutoff_date": cutoff,
                "label_complete": True,
                "equity_to_assets_pct": 7.1,
                "adjusted_equity_to_assets_pct": -2.4,
                "uninsured_deposits_pct": 89.5,
                "noncurrent_assets_to_assets_pct": 0.1,
                "roa": 0.9,
                "run_risk_flag": True,
                "run_risk_assessable": True,
            },
            # 2024 quarter (2024-06-29 + 730d = 2026-06-29 > 2025-06-30 -> 24m NOT closed -> None!)
            # Missed bank: rank 50 (> 25) and run_risk_flag False.
            {
                "cert": 55555,
                "name": "Fraud Missed Bank",
                "stalp": "KS",
                "as_of_date": date(2024, 6, 29),
                "score": 1.0,
                "score_rank": 50,
                "failed_within_12m": True,
                "failed_within_24m": True,
                "label_faildate": date(2024, 10, 1),
                "label_cutoff_date": cutoff,
                "label_complete": True,
                "equity_to_assets_pct": 10.2,
                "adjusted_equity_to_assets_pct": 9.8,
                "uninsured_deposits_pct": 18.0,
                "noncurrent_assets_to_assets_pct": 0.2,
                "roa": 1.05,
                "run_risk_flag": False,
                "run_risk_assessable": True,
            },
        ]
    )

    bt = backtest.run_backtest(df)

    rr_by_year = {r.year: r for r in bt.run_risk_by_year}
    assert rr_by_year[2022].flagged == 1
    assert rr_by_year[2022].failed_within_12m == 0
    assert rr_by_year[2022].failed_within_24m == 1
    assert rr_by_year[2024].failed_within_24m is None

    assert len(bt.case_studies) == 1
    cs = bt.case_studies[0]
    assert cs.cert == 24735
    assert cs.as_of_date == date(2023, 3, 31)
    assert cs.first_run_risk_date == date(2022, 6, 30)
    assert cs.lead_days == (date(2023, 8, 1) - date(2023, 3, 31)).days

    assert [m.cert for m in bt.missed_since_2014] == [55555]
    assert sum(b.n for b in bt.score_bands) == 3
    assert bt.score_bands[0].n == 1  # score == 0.0
    assert bt.score_bands[-1].n == 1  # score == 1.0


def test_thin_equity_splits_by_regulatory_capital_and_counts_each_bank_once() -> None:
    day = date(2023, 12, 29)
    rows = [
        # cert, as_of_date, equity, leverage ratio, failed
        (1, day, -3.0, 9.0, False),
        (1, date(2024, 3, 30), -2.0, 9.1, False),
        (2, day, 1.0, 1.5, True),
        (3, day, 2.0, 5.0, False),
        (4, day, 9.0, 9.0, True),  # enough equity
        (5, date(2013, 12, 29), 1.0, 1.0, True),  # before 2014
    ]
    frame = pd.DataFrame(rows, columns=["cert", "as_of_date", "equity_to_assets_pct", "rbc1aaj", "failed_within_12m"])
    frame = frame.assign(label_complete=True, score=0.01, score_rank=1)
    result = [(r.label, r.banks, r.failed) for r in backtest.compute_thin_equity(frame)]
    assert result == [("above 5%", 1, 0), ("5% or less", 2, 1)]
