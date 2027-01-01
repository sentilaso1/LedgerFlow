from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")

from ledgerflow import county  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def built(tmp_path: Path) -> Path:
    rows = [
        (2022, 1, "OLD NAME", 60, 3, True), (2022, 2, "BIG", 40, 1, False), (2022, 3, "EMPTY", 0, 1, False),
        (2023, 2, "BIG", 100, 4, False), (2025, 2, "BIG", 90, 2, False),
    ]
    held = pd.DataFrame(rows, columns=["year", "cert", "bank_name", "deposits_usd_k", "branches", "main_office_here"])
    held["county_fips"], held["county_name"], held["state"] = "01001", "Autauga", "AL"
    held.to_parquet(tmp_path / county.DEPOSITS_FILE)
    fails = [(1, "OLD NAME", "2023-03-10", "BIG"), (9, "ELSEWHERE", "2009-07-02", "0"), (2, "BIG", "2026-06-30", "0")]
    frame = pd.DataFrame(fails, columns=["cert", "name", "faildate", "bidname"])
    frame["faildate"] = pd.to_datetime(frame["faildate"])
    frame.to_parquet(tmp_path / county.FAILURES_FILE)
    places = county.counties_of_cities([("PRATTVILLE", "AL", 1001)] * 9 + [("prattville ", "AL", "01051"), ("Far", "AL", 1099), (None, "AL", 1)])
    assert places == [["Prattville", "AL", ["01001", "01051"]], ["Far", "AL", ["01099"]]]
    pd.DataFrame(places, columns=["city", "state", "counties"]).to_parquet(tmp_path / county.CITIES_FILE)
    assert county.build(tmp_path, tmp_path / "out") == {"counties": 1, "rows": 5, "cities": 1}
    return tmp_path / "out"


def test_a_county_file_holds_only_its_own_banks_and_failures(built: Path) -> None:
    data = json.loads((built / "01001.json").read_text(encoding="utf-8"))
    assert data["failed"] == {"1": ["2023-03-10", "BIG"], "2": ["2026-06-30", ""]}
    assert [row[1] for row in data["years"]["2022"]] == [60, 40, 0]
    assert json.loads((built / "cities.json").read_text(encoding="utf-8")) == [["Prattville", "AL", ["01001"]]]
    assert json.loads((built / "index.json").read_text(encoding="utf-8"))["counties"] == [["01001", "Autauga", "AL", 2025, 90]]


def test_a_failure_belongs_to_the_june_before_it() -> None:
    assert [county.june_before(pd.Timestamp(d)) for d in ("2009-06-30", "2009-07-01", "2009-12-31", "2010-01-01")] == [2008, 2009, 2009, 2009]


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
def test_the_page_counts_shares_and_failures(built: Path) -> None:
    script = f"""
        const M = require({json.dumps(str(ROOT / "docs/county/countymath.js"))}), c = require({json.dumps(str(built / "01001.json"))});
        const s = M.summary(c, 2022);
        console.log(JSON.stringify([s.total, s.banks, s.offices, s.largest, s.top3, s.rows[0].name, M.summary(c, 2024), M.failures(c),
            ["2009-06-30", "2009-07-01", "2010-01-01"].map(M.juneBefore),
            M.looksBookedFromElsewhere({{share: .5, deposits: 3e6, offices: 2}}), M.looksBookedFromElsewhere({{share: .05, deposits: 3e6, offices: 2}})]));
    """
    out = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert out == [
        100, 3, 5, 0.6, 1, "OLD NAME", None,
        [  # the bank without offices here is not listed; the largest share comes first
            {"name": "BIG", "day": "2026-06-30", "buyer": "", "june": 2025, "share": 1, "offices": 2},
            {"name": "OLD NAME", "day": "2023-03-10", "buyer": "BIG", "june": 2022, "share": 0.6, "offices": 3},
        ],
        [2008, 2009, 2009], True, False,
    ]
