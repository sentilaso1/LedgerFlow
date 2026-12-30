"""Unit tests for watchlist tiers, lens attribution, peer standouts, and rank deltas."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("sklearn")

from ledgerflow.watch import watchlist  # noqa: E402


def test_tiers_and_flagged_by_rules() -> None:
    """Check review, monitor, and none boundaries plus model/run_risk/both attribution."""
    assert watchlist.assign_tier(1, False) == "review"
    assert watchlist.assign_tier(25, False) == "review"
    assert watchlist.assign_tier(26, False) == "monitor"
    assert watchlist.assign_tier(100, False) == "monitor"
    assert watchlist.assign_tier(101, False) == "none"
    assert watchlist.assign_tier(450, True) == "review"

    assert watchlist.assign_flagged_by(10, False) == "model"
    assert watchlist.assign_flagged_by(10, True) == "both"
    assert watchlist.assign_flagged_by(60, False) == "model"
    assert watchlist.assign_flagged_by(60, True) == "both"
    assert watchlist.assign_flagged_by(450, True) == "run_risk"
    assert watchlist.assign_flagged_by(450, False) == ""


def test_standouts_peer_groups_worst_5pct_cap_and_ordering() -> None:
    """Standouts compare within asset-size peers, cap at 3 facts, and order worst percentile first."""
    # Create 40 banks in <100M (`asset = 50_000` -> $50M) so:
    # - rank 1 / 40 = 2.5% (<= 5%)
    # - rank 2 / 40 = 5.0% (<= 5%)
    # - rank 3 / 40 = 7.5% (> 5%, excluded)
    rows: list[dict[str, Any]] = []
    for i in range(40):
        rows.append(
            {
                "cert": 1000 + i,
                "as_of_date": date(2025, 12, 31),
                "name": f"Community Bank {i}",
                "stalp": "TX",
                "asset": 50_000.0,
                "score": 0.5 / (i + 1),
                "score_rank": i + 1,
                "run_risk_flag": False,
                "roa": 0.98,
                "equity_to_assets_pct": 10.50,
                "noncurrent_assets_to_assets_pct": 0.40,
                "ntlnlsr": 0.15,
                "asset_growth_1y_pct": 4.00,
                "net_loans_to_deposits_pct": 72.00,
                "coredep_to_assets_pct": 80.00,
                "adjusted_equity_to_assets_pct": 10.00,
            }
        )

    # Make bank 1001 rank #1 worst on equity, noncurrent, ntlnlsr, asset_growth so bank 1000 can be:
    # - rank #1 worst (1/40 = 2.5%) ONLY on ROA (-1.20%, peer median 0.98%) -> must come FIRST!
    # - rank #2 worst (2/40 = 5.0%) on equity, noncurrent, ntlnlsr, and asset_growth -> capped to 2 more!
    rows[1]["equity_to_assets_pct"] = 1.00
    rows[1]["noncurrent_assets_to_assets_pct"] = 12.00
    rows[1]["ntlnlsr"] = 6.00
    rows[1]["asset_growth_1y_pct"] = 90.00

    rows[0]["roa"] = -1.20
    rows[0]["equity_to_assets_pct"] = 2.50
    rows[0]["noncurrent_assets_to_assets_pct"] = 8.00
    rows[0]["ntlnlsr"] = 4.00
    rows[0]["asset_growth_1y_pct"] = 60.00

    # Add an outlier in >=10B (`asset = 25_000_000`) to confirm it does not pollute <100M peer medians.
    rows.append(
        {
            "cert": 9000,
            "as_of_date": date(2025, 12, 31),
            "name": "Large National Bank",
            "stalp": "NY",
            "asset": 25_000_000.0,
            "score": 0.001,
            "score_rank": 150,
            "run_risk_flag": False,
            "roa": -50.0,
            "equity_to_assets_pct": -10.0,
            "noncurrent_assets_to_assets_pct": 50.0,
            "ntlnlsr": 25.0,
            "asset_growth_1y_pct": 500.0,
            "net_loans_to_deposits_pct": 200.0,
            "coredep_to_assets_pct": 5.0,
            "adjusted_equity_to_assets_pct": -20.0,
        }
    )

    df = pd.DataFrame(rows)
    standouts = watchlist.compute_standouts(df)
    bank0_facts = standouts.iloc[0].split("; ")
    assert len(bank0_facts) == 3
    assert bank0_facts[0] == "ROA -1.20% (peer median 0.98%)"
    assert bank0_facts[1] == "Equity/assets 2.50% (peer median 10.50%)"
    assert bank0_facts[2] == "Noncurrent assets 8.00% (peer median 0.40%)"


def test_watchlist_latest_quarter_rank_change_and_new_on_list() -> None:
    """Watchlist includes only latest-quarter review/monitor rows with prior-quarter rank deltas."""
    df = pd.DataFrame(
        [
            # Previous quarter: cert 10 was rank 80 (monitor); cert 20 was rank 140 (none)
            {
                "cert": 10,
                "as_of_date": date(2025, 9, 30),
                "score": 0.1,
                "score_rank": 80,
                "run_risk_flag": False,
            },
            {
                "cert": 20,
                "as_of_date": date(2025, 9, 30),
                "score": 0.02,
                "score_rank": 140,
                "run_risk_flag": False,
            },
            {
                "cert": 30,
                "as_of_date": date(2025, 9, 30),
                "score": 0.01,
                "score_rank": 200,
                "run_risk_flag": False,
            },
            # Latest quarter
            {
                "cert": 10,
                "name": "Alpha Bank",
                "stalp": "IL",
                "asset": 300_000.0,
                "as_of_date": date(2025, 12, 31),
                "score": 0.4,
                "score_rank": 15,
                "run_risk_flag": False,
            },
            {
                "cert": 20,
                "name": "Beta Bank",
                "stalp": "CA",
                "asset": 2_500_000.0,
                "as_of_date": date(2025, 12, 31),
                "score": 0.01,
                "score_rank": 130,
                "run_risk_flag": True,
            },
            {
                "cert": 30,
                "name": "Quiet Bank",
                "stalp": "OH",
                "asset": 90_000.0,
                "as_of_date": date(2025, 12, 31),
                "score": 0.002,
                "score_rank": 180,
                "run_risk_flag": False,
            },
        ]
    )

    wl = watchlist.build_watchlist(df)
    assert set(wl["as_of_date"]) == {date(2025, 12, 31)}
    assert wl["cert"].tolist() == [10, 20]  # cert 30 has tier == "none"

    by_cert = wl.set_index("cert")
    assert by_cert.loc[10, "tier"] == "review"
    assert by_cert.loc[10, "flagged_by"] == "model"
    assert int(by_cert.loc[10, "rank_change"]) == 65  # 80 -> 15 (+65 spots)
    assert bool(by_cert.loc[10, "new_on_list"]) is False

    assert by_cert.loc[20, "tier"] == "review"
    assert by_cert.loc[20, "flagged_by"] == "run_risk"
    assert int(by_cert.loc[20, "rank_change"]) == 10  # 140 -> 130 (+10 spots)
    assert bool(by_cert.loc[20, "new_on_list"]) is True


def test_lookup_payload_gives_every_bank_its_own_figures_and_last_quarters_chance() -> None:
    def row(day: str, cert: int, score: float, rank: int, equity: float) -> dict:
        return {"as_of_date": day, "cert": cert, "name": f"Bank {cert}", "stalp": "TX", "asset": 50_000.0, "score": score,
                "score_rank": rank, "run_risk_flag": False, "equity_to_assets_pct": equity}

    frame = pd.DataFrame([row("2026-06-29", 1, 0.5, 1, 9.0), row("2026-09-29", 1, 0.001, 2, 10.0), row("2026-09-29", 1, 0.3, 1, 4.0)])
    frame.loc[2, "cert"] = 2
    # an older quarter must never be taken for the previous one
    frame = pd.concat([pd.DataFrame([row("2026-03-30", 2, 0.9, 1, 1.0)]), frame], ignore_index=True)
    payload = watchlist.lookup_payload(frame)
    banks = {b[0]: b for b in payload["banks"]}
    assert banks[1][5:7] == [2, 0.1] and banks[1][8] == 10.0 and banks[1][-1] == 50.0
    assert banks[2][-1] is None
    assert payload["medians"][banks[1][4]][0] == 7.0
