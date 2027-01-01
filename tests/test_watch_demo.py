from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")

from ledgerflow.watch import demo  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
Q1, Q2 = date(2014, 3, 31), date(2014, 6, 29)


def _scored() -> pd.DataFrame:
    """Bank 1 fails in November 2014, bank 2 is still open, bank 3 was rescued. Q2 has no closed outcome for bank 2."""
    rows = []
    for day in (Q1, Q2):
        for cert, rank, equity in ((1, 2, 1.0), (2, 1, 5.0), (3, 3, 9.0)):
            rows.append(
                {
                    "cert": cert, "as_of_date": day, "score": 1 / (rank + 1), "score_rank": rank, "name": f"Bank {cert}",
                    "stalp": "GA", "asset": 250_400.0, "equity_to_assets_pct": equity, "noncurrent_assets_to_assets_pct": 1.0,
                    "run_risk_flag": False, "label_complete": True, "failed_within_12m": cert == 1,
                    "label_faildate": date(2014, 11, 7) if cert == 1 else None,
                }
            )
    return pd.DataFrame(rows)


def _failures() -> pd.DataFrame:
    return pd.DataFrame(
        [
            {"cert": 1.0, "name": "BANK ONE", "faildate": date(2014, 11, 7), "restype": "FAILURE"},
            {"cert": 3.0, "name": "BANK THREE", "faildate": date(2014, 12, 1), "restype": "ASSISTANCE"},
            {"cert": None, "name": "OLD BANK", "faildate": date(1950, 1, 1), "restype": "FAILURE"},
        ]
    )


def test_only_failed_banks_leave_the_building() -> None:
    payload = demo.build_payload(_scored(), _failures(), date(2026, 12, 31))
    assert [bank["name"] for bank in payload["banks"]] == ["BANK ONE"]
    assert "Bank 2" not in json.dumps(payload) and "THREE" not in json.dumps(payload)
    bank = payload["banks"][0]
    assert (bank["state"], bank["assets_musd"], bank["failed"]) == ("GA", 250, "2014-11-07")
    assert bank["ranks"] == [[0, 2, 1, 1, 0, 1], [1, 2, 1, 1, 0, 1]]
    assert payload["quarters"][0] == {"date": "2014-03-31", "report": "2013-12-31", "banks": 3}


def test_a_total_that_differs_from_the_backtest_stops_the_export() -> None:
    payload = demo.build_payload(_scored(), _failures(), date(2026, 12, 31))
    era = {
        "era": "2014-2025", "start_year": 2014, "end_year": 2025, "n": 10, "failed_banks": 1, "caught": 1,
        "low_equity_caught": 1, "high_noncurrent_to_equity_caught": 1,
    }
    assert demo.check_against_backtest(payload, {"backtest": {"era_top_n": [era]}}) == 1
    with pytest.raises(RuntimeError, match="page"):
        demo.check_against_backtest(payload, {"backtest": {"era_top_n": [{**era, "caught": 0}]}})
    with pytest.raises(RuntimeError, match="no period"):
        demo.check_against_backtest(payload, {"backtest": {"era_top_n": []}})


def test_the_committed_page_data_adds_up_to_the_committed_backtest() -> None:
    payload = json.loads((ROOT / "docs/demo/data.json").read_text(encoding="utf-8"))
    published = json.loads((ROOT / "docs/watch/backtest.json").read_text(encoding="utf-8"))
    assert demo.check_against_backtest(payload, published) == 12
    assert all(bank["failed"] <= payload["as_of"] for bank in payload["banks"])
