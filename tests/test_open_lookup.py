from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")

from ledgerflow.opendata import lookup  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _row(**change) -> dict:
    row = {
        "cik": "0000000001", "metric": "revenue", "concept": "Revenues", "period_start": "2017-01-01",
        "period_end": "2017-12-31", "version_no": 1, "value": 10.0, "known_from": "2018-02-23", "form": "10-K",
        "scale_doubtful": False, "accession_number": "a-1",
    }
    return {**row, **change}


def _frame(*rows: dict) -> pd.DataFrame:
    frame = pd.DataFrame(rows)
    for name in ("period_start", "period_end", "known_from"):
        frame[name] = pd.to_datetime(frame[name])
    return frame


def test_only_years_of_an_annual_report_and_one_end_per_year() -> None:
    kept = lookup.fiscal_years(
        _frame(
            _row(), _row(metric="net_income", concept="NetIncomeLoss"),
            _row(metric="net_income", concept="ProfitLoss", period_end="2017-12-30"),  # the same year, one day off
            _row(period_end="2018-03-31", form="10-Q"),  # twelve months that are not a fiscal year
            _row(period_end="2016-12-31"), _row(period_end="2016-12-31", version_no=2, form="8-K"),
        )
    )
    assert sorted(kept["period_end"].dt.strftime("%Y-%m-%d")) == ["2016-12-31"] * 2 + ["2017-12-31"] * 2


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_the_page_shows_what_was_public_on_the_day() -> None:
    rows = [
        ("0000000001", "eps_diluted", "2017-12-31", "EarningsPerShareDiluted", "2017-01-01", False, 3.0, "2018-02-23", "10-K", "a-1"),
        ("0000000001", "eps_diluted", "2017-12-31", "EarningsPerShareDiluted", "2017-01-01", False, 1.0, "2019-02-26", "10-K", "a-2"),
        ("0000000001", "eps_diluted", "2018-12-31", "EarningsPerShareDiluted", "2018-01-01", False, 6.0, "2018-02-23", "10-K", "a-1"),
        ("0000000001", "eps_diluted", "2018-12-31", "EarningsPerShareDiluted", "2018-01-01", False, 2.0, "2019-02-26", "10-K", "a-2"),
        ("0000000001", "revenue", "2017-12-31", "Revenues", "2017-01-01", False, 7.0, "2019-02-26", "10-K", "a-2"),
        ("0000000001", "revenue", "2017-12-31", "SalesRevenueNet", "2017-01-01", False, 10.0, "2018-02-23", "10-K", "a-1"),
    ]
    company = lookup.pack(rows, lookup.concept_order())["0000000001"]
    script = f"""
        const A = require({json.dumps(str(ROOT / "docs/company/asknown.js"))}), c = {json.dumps(company)};
        const at = (m, day) => {{ const p = A.pick(c, m, "2017-12-31", day); return p && [p.value, p.today, p.changed]; }};
        console.log(JSON.stringify([at(0, "2018-02-23"), at(0, "2018-02-24"), at(0, "2019-02-27"), at(3, "2018-06-01"), at(3, "2019-02-26"),
            at(3, "2019-02-27"), A.years(c, "2018-02-23"), A.stops(c), A.splits(c, 3, 2),
            A.pick(c, 0, "2017-12-31", "2018-06-01").otherTag, A.values(c, 0, "2017-12-31").map(v => v.value)]));
    """
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [
        None, [10, 7, True], [7, 7, False],  # public from the day after; changed, also when the tag changed
        [3, 1, True], [3, 1, True], [1, 1, False], [], ["2018-02-23", "2019-02-26"], [{"day": "2019-02-26", "ends": ["2017-12-31", "2018-12-31"]}],
        True, [10, 7],
    ]
