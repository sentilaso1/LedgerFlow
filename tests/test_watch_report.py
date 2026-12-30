"""Unit tests for public/private report privacy rules, section order, and HTML escaping."""

from __future__ import annotations

import dataclasses
import json
import re
from datetime import date, datetime, timezone

from ledgerflow.watch import backtest, report


def _sample_watch_result() -> report.WatchResult:
    bt = backtest.BacktestResult(
        label_cutoff_date=date(2026, 9, 30),
        complete_quarters=96,
        complete_rows=520_000,
        headline_caught_since_2014=31,
        headline_failed_since_2014=39,
        headline_member_range=(30, 32),
        era_top_n=(
            backtest.EraTopNRow(
                era="2014-2025",
                start_year=2014,
                end_year=2025,
                n=10,
                quarters=48,
                failed_banks=39,
                caught=22,
                caught_pct=56.41,
                distinct_banks_flagged=110,
                reviews=480,
                median_lead_days=210.0,
                low_equity_caught=18,
                low_equity_caught_pct=46.15,
                high_noncurrent_to_equity_caught=20,
                high_noncurrent_to_equity_caught_pct=51.28,
                extra_reviews_per_extra_bank=None,
            ),
            backtest.EraTopNRow(
                era="2014-2025",
                start_year=2014,
                end_year=2025,
                n=25,
                quarters=48,
                failed_banks=39,
                caught=31,
                caught_pct=79.49,
                distinct_banks_flagged=240,
                reviews=1200,
                median_lead_days=245.0,
                low_equity_caught=25,
                low_equity_caught_pct=64.10,
                high_noncurrent_to_equity_caught=27,
                high_noncurrent_to_equity_caught_pct=69.23,
                extra_reviews_per_extra_bank=80.0,
            ),
        ),
        score_bands=(
            backtest.ScoreBandRow(0.0, 0.0005, False, 400_000, 12, 0.00012, 0.00003),
            backtest.ScoreBandRow(0.5, 1.0, True, 200, 140, 0.72, 0.70),
        ),
        yearly_expected_actual=(
            backtest.YearlyExpectedActualRow(2024, date(2024, 12, 29), 4500, 3.4, 2),
        ),
        run_risk_by_year=(
            backtest.RunRiskYearRow(2022, 4700, 9, 2, 3),
            backtest.RunRiskYearRow(2025, 4480, 4, 0, None),
        ),
        case_studies=(
            backtest.CaseStudyRow(
                cert=24735,
                name="Silicon Valley Bank",
                as_of_date=date(2022, 12, 29),
                label_faildate=date(2023, 3, 10),
                score_rank=1420,
                banks_scored=4706,
                equity_to_assets_pct=7.25,
                adjusted_equity_to_assets_pct=-0.40,
                uninsured_deposits_pct=93.8,
                run_risk_flag=True,
                lead_days=71,
                first_run_risk_date=date(2022, 6, 29),
            ),
        ),
        missed_since_2014=(
            backtest.MissedBankRow(
                cert=13963,
                name="Heartland Tri-State Bank",
                stalp="KS",
                as_of_date=date(2023, 6, 29),
                label_faildate=date(2023, 7, 28),
                score_rank=2100,
                best_score_rank=1850,
                equity_to_assets_pct=9.80,
                noncurrent_assets_to_assets_pct=0.15,
                roa=1.12,
            ),
        ),
    )
    watchlist_rows = [
        {
            "as_of_date": date(2026, 9, 29),
            "cert": 88421,
            "name": "Operating Harbor Bank",
            "stalp": "WA",
            "asset": 750_000.0,
            "tier": "review",
            "flagged_by": "model",
            "score_rank": 1,
            "rank_change": 12,
            "new_on_list": False,
            "standout": "ROA -1.20% (peer median 0.98%)",
        },
        {
            "as_of_date": date(2026, 9, 29),
            "cert": 77531,
            "name": "Operating Prairie Bank",
            "stalp": "NE",
            "asset": 3_200_000.0,
            "tier": "monitor",
            "flagged_by": "model",
            "score_rank": 42,
            "rank_change": None,
            "new_on_list": True,
            "standout": "Noncurrent assets 4.50% (peer median 0.35%)",
        },
    ]
    return report.WatchResult(
        as_of_date=date(2026, 9, 29),
        scored_rows=538_000,
        scored_quarters=100,
        features_snapshot_id=9001,
        solvency_snapshot_id=9002,
        failures_snapshot_id=9003,
        scored_at=datetime(2026, 12, 30, 10, 0, tzinfo=timezone.utc),
        backtest=bt,
        watchlist=watchlist_rows,
    )


def test_public_report_excludes_operating_bank_names_and_certs_while_private_includes_them() -> None:
    """When public is True, no operating bank name or cert appears anywhere; failed banks may be named."""
    res = _sample_watch_result()
    public_html = report.render(res, public=True)
    private_html = report.render(res, public=False)
    public_json = json.dumps(res.to_public_dict())

    for operating_token in ("Operating Harbor Bank", "88421", "Operating Prairie Bank", "77531"):
        assert operating_token not in public_html
        assert operating_token not in public_json
        if operating_token in ("Operating Harbor Bank", "Operating Prairie Bank"):
            assert operating_token in private_html

    for failed_token in ("Silicon Valley Bank", "24735", "Heartland Tri-State Bank", "13963"):
        assert failed_token in public_html
        assert failed_token in private_html


def test_report_section_order_self_contained_and_html_escaping() -> None:
    """Verify exact section ordering, zero external assets/JS, dark mode CSS, SVG, and escaping."""
    base = _sample_watch_result()
    xss_watch = [
        {
            "as_of_date": date(2026, 9, 29),
            "cert": 88421,
            "name": '<script>alert("name")</script> & Co',
            "stalp": "<CA>",
            "asset": 150_000.0,
            "tier": "review",
            "flagged_by": 'both"onclick="bad()',
            "score_rank": 1,
            "rank_change": -3,
            "new_on_list": False,
            "standout": '<img src=x onerror=alert(1)> ROA -1.20%',
        }
    ]
    res = report.WatchResult(
        as_of_date=base.as_of_date,
        scored_rows=base.scored_rows,
        scored_quarters=base.scored_quarters,
        features_snapshot_id=base.features_snapshot_id,
        solvency_snapshot_id=base.solvency_snapshot_id,
        failures_snapshot_id=base.failures_snapshot_id,
        scored_at=base.scored_at,
        backtest=base.backtest,
        watchlist=xss_watch,
    )

    html_out = report.render(res, public=False)
    assert "<script" not in html_out.lower()
    assert "http://" not in html_out.lower()
    # Links are fine; nothing may be loaded from outside.
    assert not re.search(r"<(script|link|img|iframe)[^>]*https?://|@import|url\(", html_out.lower())
    assert "prefers-color-scheme: dark" in html_out
    assert "overflow-x: auto" in html_out
    assert "<svg" in html_out
    assert "&lt;script&gt;alert(&quot;name&quot;)&lt;/script&gt; &amp; Co" in html_out
    assert "&lt;img src=x onerror=alert(1)&gt;" in html_out

    s1 = html_out.index("Reviewing 25 banks each quarter would have caught 31 of 39 failures since 2014")
    s2 = html_out.index("How many banks to review")
    s3 = html_out.index("What the model cannot see")
    s4 = html_out.index("How far to trust it")
    s5 = html_out.index("This quarter's watchlist")
    assert s1 < s5 < s2 < s3 < s4


def test_private_report_states_chance_and_check_result_for_each_bank() -> None:
    """A reader must not have to guess a bank's chance of failing or whether the second check ran."""
    base = _sample_watch_result()
    row = dict(base.watchlist[0], score=0.0001, run_risk_flag=False, uninsured_deposits_pct=16.0)
    rows = [
        dict(row, equity_to_assets_pct=-4.95, adjusted_equity_to_assets_pct=-4.95, rank_change=-5),
        dict(row, equity_to_assets_pct=9.0, adjusted_equity_to_assets_pct=8.0, uninsured_deposits_pct=float("nan")),
        dict(row, equity_to_assets_pct=9.0, adjusted_equity_to_assets_pct=1.0, run_risk_flag=True, flagged_by="run_risk"),
    ]
    html_out = report.render(dataclasses.replace(base, watchlist=rows, banks_scored=4400), public=False)
    assert "0.01%<br>" in html_out
    assert "5 places safer" in html_out and "12 places riskier" in html_out
    assert "not flagged: under half of deposits uninsured" in html_out
    assert "not checked: figures not reported" in html_out
    assert "<td>flagged</td>" in html_out and "hidden-loss check</td>" in html_out
    assert "Rank 1 is the riskiest of the 4,400 banks scored this quarter" in html_out
    assert "reports for 2026-07-01" in html_out  # sample as-of date minus the 90-day reporting lag
    assert "run-risk" not in html_out.lower() and "run_risk" not in html_out


def test_one_bank_search_is_private_and_escapes_its_data() -> None:
    lookup = {"columns": [], "medians": {}, "banks": [[1, "</script><b>Open Bank", "TX"]]}
    result = dataclasses.replace(_sample_watch_result(), lookup=lookup)
    private = report.render(result, public=False)
    assert 'id="bank-query"' in private
    assert "</script><b>Open Bank" not in private and "\\u003c/script>\\u003cb>Open Bank" in private
    public = report.render(result, public=True)
    assert "Open Bank" not in public and "bank-query" not in public


def test_flag_history_shows_both_sides() -> None:
    base = _sample_watch_result()
    rows = tuple(backtest.ThinEquityRow(label, n, f) for label, n, f in (("hidden", 7, 2), ("visible", 7, 0), ("weak", 1, 1)))
    out = report.render(
        dataclasses.replace(base, backtest=dataclasses.replace(base.backtest, hidden_loss_since_2014=rows)), public=True
    )
    assert "2 of 7 failed within 12 months" in out and "0 of 7 where it was already 2% or less" in out
