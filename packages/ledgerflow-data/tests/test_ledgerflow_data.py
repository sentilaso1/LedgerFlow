from __future__ import annotations

import hashlib
import json

import ledgerflow_data as lf
import pandas as pd
import pytest

COLUMNS = ["cik", "metric", "concept", "unit", "period_start", "period_end", "value", "known_from", "known_to", "scale_doubtful", "form", "accession_number"]
OLD, NEW = "NetIncomeLoss", "ProfitLoss"


@pytest.fixture
def data(tmp_path, monkeypatch):
    """Two small companies: a loss of 5 that becomes 8 a year later, and a better tag that appears later."""
    rows = [
        ("0000000001", "net_income", OLD, "USD", "2017-01-01", "2017-12-31", -5.0, "2018-02-23", "2019-02-26", False, "10-K", "0000000001-18-000001"),
        ("0000000001", "net_income", OLD, "USD", "2017-01-01", "2017-12-31", -8.0, "2019-02-26", None, False, "10-K", "0000000001-19-000001"),
        ("0000000001", "net_income", NEW, "USD", "2017-01-01", "2017-12-31", -4.0, "2018-02-23", None, False, "10-K", "0000000001-18-000001"),
        ("0000000001", "net_income", OLD, "USD", "2016-01-01", "2016-12-31", 7000.0, "2018-02-23", None, True, "10-K", "0000000001-18-000001"),
        ("0000000001", "net_income", OLD, "USD", "2017-07-01", "2018-06-30", 3.0, "2018-08-01", None, False, "10-Q", "0000000001-18-000002"),
        ("0000000002", "revenue", "Revenues", "USD", "2017-01-01", "2017-12-31", 9.0, "2018-03-01", None, False, "10-K", "0000000002-18-000001"),
    ]
    v = pd.DataFrame(rows, columns=COLUMNS)
    for c in ("period_start", "period_end", "known_from", "known_to"):
        v[c] = pd.to_datetime(v[c])
    c = pd.DataFrame({"cik": ["0000000001", "0000000002"], "name": ["GENERAL THINGS", "GENERAL STUFF"], "ticker": ["GT", None]})
    c.loc[2] = ["0000000003", "GENERAL HOLDINGS", "GH"]
    m = pd.DataFrame({"cik": ["0000000001", "0000000002"], "as_of_date": pd.to_datetime(["2018-06-30"] * 2), "has_implausible_value": [False, True]})
    d = pd.DataFrame({"year": [2022, 2022, 2021], "county_fips": ["06085"] * 3, "county_name": ["Santa Clara"] * 3, "state": ["CA"] * 3, "cert": [1, 2, 1], "deposits_usd_k": [25, 75, 10]})
    entries = {}
    for name, frame in {"annual_figure_versions.parquet": v, "companies.parquet": c, "fundamentals_as_known.parquet": m, "deposits.parquet": d}.items():
        frame.to_parquet(tmp_path / name)
        body = (tmp_path / name).read_bytes()
        entries[name] = {"url": (tmp_path / name).as_uri(), "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    monkeypatch.setenv("LEDGERFLOW_DATA_DIR", str(tmp_path / "cache"))
    monkeypatch.setattr(lf, "_FILES", entries)
    monkeypatch.setattr(lf, "_TAGS", {"net_income": [OLD, NEW], "revenue": ["Revenues"]})
    lf._companies.cache_clear()
    lf._versions.cache_clear()
    yield entries
    lf._companies.cache_clear()
    lf._versions.cache_clear()


def test_a_figure_counts_from_the_day_after_it_was_filed(data):
    with pytest.raises(LookupError, match="first figure here was filed on 2018-02-23"):
        lf.company("GT", on="2018-02-23")
    assert lf.company("gt", on="2018-02-24").loc["net_income"].to_dict() == {"2017-12-31": -5.0}
    assert lf.company("GT", on="2019-02-26").loc["net_income", "2017-12-31"] == -5.0
    assert lf.company("1", on="2019-02-27").loc["net_income", "2017-12-31"] == -8.0
    assert lf.company("GT").loc["net_income", "2017-12-31"] == -8.0


def test_history_shows_every_version_and_its_filing(data):
    h = lf.history("GT", "net_income", 2017)
    assert h["value"].tolist() == [-5.0, -4.0, -8.0] and h["used_today"].tolist() == [False, False, True]
    assert h["filing"].iloc[2] == "https://www.sec.gov/Archives/edgar/data/1/000000000119000001"
    with pytest.raises(KeyError, match="there are net_income, revenue"):
        lf.history("GT", "profit", 2017)


def test_an_unclear_name_is_an_error_that_helps(data):
    with pytest.raises(LookupError, match=r"not a ticker.*GENERAL STUFF \(no ticker, 0000000002\)"):
        lf.company("general")
    with pytest.raises(LookupError, match="not a ticker"):  # one company only, but a name is no proof
        lf.company("STUFF")
    assert lf.company("general stuff").loc["revenue", "2017-12-31"] == 9.0
    with pytest.raises(LookupError, match="no annual figures here.*GENERAL THINGS"):  # the ticker moved to a new holding company
        lf.company("GH")
    with pytest.raises(LookupError, match="no year of 'GT' ended in 1995; there are 2016 to 2017"):
        lf.history("GT", "net_income", 1995)
    with pytest.raises(LookupError, match="no company"):
        lf.company("XYZ")


def test_one_row_per_company_at_the_last_month_end(data):
    assert lf.all_companies("2018-07-15").index.tolist() == ["0000000001"]
    assert len(lf.all_companies("2018-06-30", keep_implausible=True)) == 2
    with pytest.raises(LookupError, match="2018-05-31"):
        lf.all_companies("2018-06-29")


def test_county_shares(data):
    c = lf.county("santa clara", "ca", 2022)
    assert c["share_pct"].tolist() == [75.0, 25.0] and c["cert"].tolist() == [2, 1]
    assert lf.county("06085", "CA")["year"].tolist() == [2021, 2022, 2022]
    assert len(lf.county("Santa Clara County", "California", 2022)) == 2
    for args, text in [(("Santa Clarra", "CA"), "Did you mean Santa Clara"), (("Santa Clara", "CA", 1990), "years from 2021 to 2022"), (("Santa Clara", "ZZ"), "no state")]:
        with pytest.raises(LookupError, match=text):
            lf.county(*args)


@pytest.mark.parametrize("day", ["02/03/2018", 2018, "2018", "2999-01-01"])
def test_a_day_that_could_be_misread_is_refused(data, day):
    with pytest.raises(ValueError, match="write the day|in the future"):
        lf.company("GT", on=day)


def test_a_changed_file_is_refused_and_not_kept(data, tmp_path):
    data["companies.parquet"]["sha256"] = "0" * 64
    with pytest.raises(RuntimeError, match="Nothing was kept"):
        lf.path("companies.parquet")
    assert not [p for p in (tmp_path / "cache").rglob("*") if p.is_file()]


def test_the_lists_shipped_with_the_package_are_complete():
    names = json.loads((lf._HERE / "files.json").read_text())
    assert set(names) == {"annual_figure_versions.parquet", "bank_failures.parquet", "bank_quarters.parquet", "companies.parquet",
                          "credit_union_failures.csv", "deposits.parquet", "fundamentals_as_known.parquet"}  # fmt: skip
    assert all(len(f["sha256"]) == 64 and f["url"].startswith("https://") for f in names.values())
