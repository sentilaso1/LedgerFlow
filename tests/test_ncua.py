from __future__ import annotations

import zipfile
from datetime import date
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")

from ledgerflow import ncua  # noqa: E402


def quarter(folder: Path, stamp: str, *, upper: bool, **amounts: float) -> Path:
    path = folder / f"{stamp}.zip"
    values = {"010": 1000, "018": 800, "025B": 500, "719": 10, "041B": 20, "550": 6, "551": 1, "661A": 5, "997": 100, "798A": 5, "115": 40, "350": 10, "117": 10, "671": 30, **amounts}
    first = {k: v for k, v in values.items() if k not in ("661A", "997")}
    second = {k: values[k] for k in ("661A", "997", "010")}  # an account can be in two tables
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("FOICU.txt" if upper else "foicu.txt", '"CU_NUMBER","CU_TYPE","CU_NAME","CITY","STATE"\n7,1,"ST. MARY\'S","LOGAN","WV"\n')
        for name, part in (("fs220.txt", first), ("FS220A.txt", second)):
            z.writestr(name.upper() if upper else name, "CU_Number," + ",".join(f"ACCT_{k}" for k in part) + "\n7," + ",".join(map(str, part.values())) + "\n")
    return path


def test_figures_from_three_quarters(tmp_path: Path) -> None:
    files = [quarter(tmp_path, "202106", upper=False, **{"010": 800}), quarter(tmp_path, "202112", upper=False), quarter(tmp_path, "202206", upper=True, **{"010": 1000})]
    f = ncua.figures(pd.concat(map(ncua.read_quarter, files), ignore_index=True)).set_index("report_date").loc["2022-06-30"]
    expected = {
        "asset_growth_1y_pct": 25, "equity_to_assets_pct": 10, "noncurrent_loans_to_loans_pct": 4, "noncurrent_assets_to_assets_pct": 2.5,
        "net_charge_offs_to_loans_pct": 2, "roa_pct": 1, "roe_pct": 10, "net_interest_margin_pct": 6, "efficiency_ratio_pct": 75, "net_loans_to_deposits_pct": 61.25,
    }  # fmt: skip
    assert {k: round(float(f[k]), 6) for k in expected} == expected
    assert f["roa_change_1y_pp"] == pytest.approx(1 - 1.25)  # half a year earlier there was no December to average with


def test_linking_needs_name_state_and_time() -> None:
    charters = pd.DataFrame(
        [(7, "ST. MARY'S", "LOGAN", "WV", date(2022, 9, 30)), (8, "ST MARYS", "ELKINS", "WV", date(2022, 9, 30)), (9, "ST. MARY'S", "LOGAN", "OH", date(2022, 9, 30)), (10, "OTHER", "LOGAN", "WV", date(2015, 9, 30))],
        columns=["cu_number", "cu_name", "city", "state", "last_report"],
    )
    row = {"day": "2022-11-15", "type": "Involuntary Liquidation", "name": "St. Mary's Federal Credit Union", "city": "Logan", "state": "West Virginia"}
    linked = ncua.link_failures([row, {**row, "city": "Beckley"}, {**row, "name": "Other Credit Union"}], charters)
    assert [x["cu_number"] for x in linked] == [7, None, None]


def test_pages_of_the_ncua() -> None:
    page = '<a href="/files/publications/data-apps/QCR201006.Zip"><a href="/files/publications/data-apps/5300Data0613Final.zip"><a href="/files/publications/analysis/call-report-data-2026-09.zip">'
    assert list(ncua.report_links(page)) == ["201006", "201306", "202609"]
    row = "<tr><td>2026</td><td>09/30/2026</td><td>Involuntary Liquidation</td><td><a>A &amp; B</a></td><td>Jackson</td><td>Mississippi</td><td>Closed</td></tr>"
    assert ncua.failure_rows(row) == [{"day": "2026-09-30", "type": "Involuntary Liquidation", "name": "A & B", "city": "Jackson", "state": "Mississippi"}]
