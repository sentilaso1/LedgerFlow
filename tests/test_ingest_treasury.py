import os
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from ledgerflow.ingest import treasury as tr
from ledgerflow.ingest.csvsrc import normalize_header, normalize_headers, parse_csv_records
from ledgerflow.ingest.fdic import SourceError
from ledgerflow.ingest.http import Response, parse_json_lexical
from ledgerflow.ingest.landing import manifest_key, page_key, summary_key, year_partition_name

FIXTURES = Path(__file__).parent / "fixtures" / "treasury"


def load_json(name: str):
    return parse_json_lexical((FIXTURES / f"{name}.json").read_bytes())


def load_csv(name: str) -> str:
    return (FIXTURES / f"{name}.csv").read_text(encoding="utf-8")


class FakeClient:
    """Serves canned JSON or text responses in order; records requested URLs."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.urls: list[str] = []

    def get_json(self, url: str) -> Response:
        self.urls.append(url)
        item = self.responses.pop(0)
        return item if isinstance(item, Response) else Response(payload=item, gz_body=b"gz-json", wire_bytes=7)

    def get_text(self, url: str, accept: str = "*/*") -> Response:
        self.urls.append(url)
        item = self.responses.pop(0)
        return item if isinstance(item, Response) else Response(payload=item, gz_body=b"gz-csv", wire_bytes=6)


def test_fiscal_url_building_filters_sort_and_bracket_encoding():
    spec = tr.SPECS["dts_operating_cash"]
    url = tr.fiscal_page_url(spec, 2020, page_number=2, page_size=10_000)
    assert url.startswith(
        "https://api.fiscaldata.treasury.gov/services/api/fiscal_service/"
        "v1/accounting/dts/operating_cash_balance?"
    )
    assert "[" not in url and "]" not in url
    assert "page%5Bnumber%5D=2" in url and "page%5Bsize%5D=10000" in url
    assert "filter=record_date:gte:2020-01-01,record_date:lte:2020-12-31" in url
    assert "sort=record_date,src_line_nbr" in url
    parsed = parse_qs(urlsplit(url).query)
    assert parsed["filter"] == ["record_date:gte:2020-01-01,record_date:lte:2020-12-31"]
    assert parsed["sort"] == ["record_date,src_line_nbr"]
    assert parsed["page[number]"] == ["2"]
    assert parsed["page[size]"] == ["10000"]


def test_probe_and_yield_curve_urls_and_endpoints():
    assert tr.SPECS["dts_deposits_withdrawals"].endpoint == (
        "v1/accounting/dts/deposits_withdrawals_operating_cash"
    )
    assert tr.SPECS["dts_debt_subject_to_limit"].endpoint == "v1/accounting/dts/debt_subject_to_limit"
    assert tr.SPECS["debt_to_penny"].endpoint == "v2/accounting/od/debt_to_penny"

    probe = tr.fiscal_probe_url(tr.SPECS["debt_to_penny"], 2025)
    assert "page%5Bnumber%5D=1" in probe and "page%5Bsize%5D=1" in probe
    assert "sort=-record_date" in probe and "fields=record_date" in probe

    yc = tr.yield_curve_url(2025)
    assert yc == (
        "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/"
        "daily-treasury-rates.csv/2025/all"
        "?type=daily_treasury_yield_curve&field_tdr_date_value=2025&page&_format=csv"
    )


def test_page_numbers_and_years_for_spec():
    assert tr.page_numbers(0) == []
    assert tr.page_numbers(1) == [1]
    assert tr.page_numbers(10_000) == [1]
    assert tr.page_numbers(10_001) == [1, 2]
    assert tr.years_for_spec(tr.SPECS["dts_operating_cash"], 1990, 2006) == [2005, 2006]
    assert tr.years_for_spec(tr.SPECS["debt_to_penny"], 1990, 1994) == [1993, 1994]
    assert tr.years_for_spec(tr.SPECS["yield_curve"], 1990, 1992) == [1990, 1991, 1992]
    assert tr.years_for_spec(tr.SPECS["dts_operating_cash"], 1990, 2000) == []


def test_csv_header_normalisation():
    assert normalize_header("Date") == "date"
    assert normalize_header("\ufeffDate") == "date"
    assert normalize_header("1 Mo") == "t_1_mo"
    assert normalize_header("1.5 Month") == "t_1_5_month"
    assert normalize_header("2 Mo") == "t_2_mo"
    assert normalize_header("10 Yr") == "t_10_yr"
    assert normalize_header("30 Yr") == "t_30_yr"

    headers = ["Date", "1 Mo", "1.5 Month", "2 Mo", "10 Yr", "30 Yr"]
    assert normalize_headers(headers) == ["date", "t_1_mo", "t_1_5_month", "t_2_mo", "t_10_yr", "t_30_yr"]

    with pytest.raises(SourceError, match="empty identifier"):
        normalize_header("   ")
    with pytest.raises(SourceError, match="duplicate CSV column"):
        normalize_headers(["1.5 Month", "1_5_month"])
    with pytest.raises(SourceError, match="expected 2 columns"):
        parse_csv_records("Date,1 Mo\n01/02/2025,4.45,extra\n")


def test_null_string_kept_as_text_in_bronze():
    pytest.importorskip("pyarrow")
    from ledgerflow.ingest.bronze import to_arrow

    payload = load_json("dts_operating_cash")
    client = FakeClient([payload])
    data = tr.fetch_fiscal_year(client, tr.SPECS["dts_operating_cash"], 2026)
    assert data.expected_rows == 4 and data.landed_rows == 4 and data.distinct_ids == 4
    assert all(rec["close_today_bal"] == "null" for rec in data.pages[0].records)

    table = to_arrow(
        [(p.number, p.records) for p in data.pages],
        data.union_keys(),
        "run_t1",
        data.source_index,
        datetime(2026, 12, 22, tzinfo=timezone.utc),
        partition="year=2026",
    )
    assert table["close_today_bal"].to_pylist() == ["null", "null", "null", "null"]
    assert table["open_month_bal"].to_pylist() == ["852148", "2245610", "2196028", "null"]
    assert table["open_today_bal"].to_pylist() == ["902930", "22877", "24077", "901730"]
    assert table["_partition"].to_pylist() == ["year=2026"] * 4

    penny = load_json("debt_to_penny")
    penny_data = tr.fetch_fiscal_year(FakeClient([penny]), tr.SPECS["debt_to_penny"], 1993)
    penny_arrow = to_arrow(
        [(1, penny_data.pages[0].records)],
        penny_data.union_keys(),
        "run_t1",
        penny_data.source_index,
        datetime(2026, 12, 22, tzinfo=timezone.utc),
        partition="year=1993",
    )
    assert penny_arrow["debt_held_public_amt"].to_pylist() == ["null", "null"]
    assert penny_arrow["tot_pub_debt_out_amt"].to_pylist() == ["4230632645015.42", "4234018725008.73"]


def test_yield_curve_parsing_and_union_columns_across_years():
    pytest.importorskip("pyarrow")
    from ledgerflow.ingest.bronze import to_arrow

    y1990 = tr.parse_yield_curve_year(load_csv("yield_curve_1990"), 1990)
    y2025 = tr.parse_yield_curve_year(load_csv("yield_curve_2025"), 2025)
    assert y1990.expected_rows == 2 and y2025.expected_rows == 2
    assert y1990.source_index.endswith("@max_date=1990-01-03")
    assert y2025.source_index.endswith("@max_date=2025-02-18")
    assert y1990.union_keys() == y2025.union_keys()
    assert {"date", "t_1_mo", "t_1_5_month", "t_10_yr", "t_30_yr"} <= set(y1990.union_keys())

    ts = datetime(2026, 12, 22, tzinfo=timezone.utc)
    t1990 = to_arrow([(1, y1990.pages[0].records)], y1990.union_keys(), "r1", y1990.source_index, ts,
                     partition="year=1990")
    t2025 = to_arrow([(1, y2025.pages[0].records)], y2025.union_keys(), "r1", y2025.source_index, ts,
                     partition="year=2025")
    # 1990 had no 1.5 Month or 1 Mo column -> NULL; 2025 had blank cell on 01/02 -> ""
    assert t1990["t_1_5_month"].to_pylist() == [None, None]
    assert t1990["t_3_mo"].to_pylist() == ["7.89", "7.83"]
    assert t2025["t_1_5_month"].to_pylist() == ["4.35", ""]
    assert t2025["t_1_mo"].to_pylist() == ["4.37", "4.45"]


def test_fiscal_paging_and_mid_fetch_count_check():
    full = load_json("dts_operating_cash")
    rows = full["data"]
    p1 = {"meta": {"total-count": "4"}, "data": rows[:2]}
    p2 = {"meta": {"total-count": "4"}, "data": rows[2:]}
    client = FakeClient([p1, p2])
    data = tr.fetch_fiscal_year(client, tr.SPECS["dts_operating_cash"], 2026, page_size=2)
    assert data.landed_rows == 4 and [p.number for p in data.pages] == [1, 2]
    assert len(client.urls) == 2 and "page%5Bnumber%5D=2" in client.urls[1]

    # Short read fails after 1 refetch
    short = {"meta": {"total-count": "4"}, "data": rows[:3]}
    with pytest.raises(SourceError, match="meta total-count is 4"):
        tr.fetch_fiscal_year(FakeClient([short, short]), tr.SPECS["dts_operating_cash"], 2026)

    # Mid-fetch total-count drift refetches and succeeds on the second attempt
    drifted = {"meta": {"total-count": "5"}, "data": rows[2:]}
    recovered = tr.fetch_fiscal_year(
        FakeClient([p1, drifted, p1, p2]), tr.SPECS["dts_operating_cash"], 2026, page_size=2
    )
    assert recovered.landed_rows == 4


def test_year_boundary_checks():
    bad_fiscal = deepcopy(load_json("dts_operating_cash"))
    bad_fiscal["data"][1]["record_date"] = "2025-12-31"
    with pytest.raises(SourceError, match="outside year 2026"):
        tr.fetch_fiscal_year(
            FakeClient([bad_fiscal, bad_fiscal]), tr.SPECS["dts_operating_cash"], 2026
        )

    bad_csv = 'Date,"1 Mo","10 Yr"\n01/02/2025,4.45,4.57\n12/31/2024,4.40,4.58\n'
    with pytest.raises(SourceError, match="outside year 2025"):
        tr.parse_yield_curve_year(bad_csv, 2025)


def test_duplicate_detection_fiscal_and_yield_curve():
    dup_fiscal = deepcopy(load_json("dts_operating_cash"))
    dup_fiscal["data"][3] = deepcopy(dup_fiscal["data"][0])
    with pytest.raises(SourceError, match="distinct rows 3 != rows 4"):
        tr.fetch_fiscal_year(
            FakeClient([dup_fiscal, dup_fiscal]), tr.SPECS["dts_operating_cash"], 2026
        )

    dup_csv = 'Date,"1 Mo","10 Yr"\n01/02/2025,4.45,4.57\n1/2/2025,4.45,4.57\n'
    with pytest.raises(SourceError, match="duplicate dates"):
        tr.parse_yield_curve_year(dup_csv, 2025)


def test_year_resume_rule_and_landing_keys():
    pytest.importorskip("pyarrow")
    from ledgerflow.ingest.bronze import should_skip_year

    done_2025 = {"source_index": "idx_2025", "expected_rows": 250}
    assert should_skip_year(done_2025, "idx_2025", 250, year=2025, current_year=2026)
    assert not should_skip_year(done_2025, "idx_2025", 250, year=2025, current_year=2026, force=True)
    assert not should_skip_year(done_2025, "idx_2025", 251, year=2025, current_year=2026)
    assert not should_skip_year(done_2025, "idx_new", 250, year=2025, current_year=2026)
    # Current year is never skipped even when expected_rows and source_index match
    done_2026 = {"source_index": "idx_2026", "expected_rows": 240}
    assert not should_skip_year(done_2026, "idx_2026", 240, year=2026, current_year=2026)

    assert year_partition_name(2025) == "year=2025"
    assert page_key("dts_operating_cash", "year=2025", 1, source="treasury", ext="json") == (
        "landing/treasury/dts_operating_cash/year=2025/page=00001.json.gz"
    )
    assert page_key("yield_curve", "year=2025", 1, source="treasury", ext="csv") == (
        "landing/treasury/yield_curve/year=2025/page=00001.csv.gz"
    )
    assert manifest_key("run1", "yield_curve", "year=2025", source="treasury") == (
        "landing/treasury/_manifests/run1/yield_curve/year=2025.json"
    )
    assert summary_key("run1", source="treasury") == "landing/treasury/_manifests/run1/summary.json"


def test_runner_treasury_skips_historical_via_probe_and_refreshes_current():
    pytest.importorskip("pyiceberg")
    pytest.importorskip("boto3")
    from ledgerflow.ingest.__main__ import Runner
    from ledgerflow.ingest.landing import Landing

    class FakeS3:
        def __init__(self):
            self.objects: dict[str, bytes] = {}

        def put_object(self, Bucket, Key, Body, ContentType):
            self.objects[Key] = Body

    class FakeBronze:
        def __init__(self, manifests):
            self.manifests = list(manifests)
            self.partitions: list[tuple[str, str, str, int]] = []

        def manifest_rows(self):
            return list(self.manifests)

        def append_manifest(self, row):
            self.manifests.append(row)

        def replace_partition(self, name, data, column, value):
            self.partitions.append((name, column, value, data.num_rows))
            return data.num_rows

    spec = tr.SPECS["dts_operating_cash"]
    idx_2025 = tr.fiscal_source_index(spec, 2025, "2025-12-31")
    idx_2026 = tr.fiscal_source_index(spec, 2026, "2026-12-18")
    t0 = datetime(2026, 12, 22, 1, 0, tzinfo=timezone.utc)
    prior_manifests = [
        {
            "dataset": "dts_operating_cash",
            "partition": "year=2025",
            "status": "ok",
            "finished_at": t0,
            "source_index": idx_2025,
            "expected_rows": 1004,
        },
        {
            "dataset": "dts_operating_cash",
            "partition": "year=2026",
            "status": "ok",
            "finished_at": t0,
            "source_index": idx_2026,
            "expected_rows": 4,
        },
    ]
    probe_2025 = {"meta": {"total-count": "1004"}, "data": [{"record_date": "2025-12-31"}]}
    full_2026 = load_json("dts_operating_cash")

    s3 = FakeS3()
    runner = object.__new__(Runner)
    runner.run_id = "run_test"
    runner.source = "treasury"
    runner.client = FakeClient([probe_2025, full_2026])
    runner.landing = Landing(s3, "lakehouse", source="treasury")
    runner.bronze = FakeBronze(prior_manifests)
    runner.stats = {}

    runner.run_treasury_dataset(spec, 2025, 2026, current_year=2026, force=False)
    stats = runner.stats["dts_operating_cash"]
    assert stats.skipped == 1 and stats.bronze == 4 and stats.failed == 0
    assert runner.bronze.partitions == [
        ("bronze.treasury_dts_operating_cash", "_partition", "year=2026", 4)
    ]
    assert "landing/treasury/dts_operating_cash/year=2026/page=00001.json.gz" in s3.objects
    assert "landing/treasury/dts_operating_cash/year=2025/page=00001.json.gz" not in s3.objects


@pytest.mark.integration
def test_treasury_end_to_end():
    """Needs the running stack (make up) and network access to Treasury endpoints."""
    pytest.importorskip("pyiceberg")
    from ledgerflow.ingest.__main__ import main

    assert (
        main(
            [
                "treasury",
                "--datasets",
                "dts_operating_cash,yield_curve",
                "--year-from",
                "2025",
                "--year-to",
                "2025",
                "--force",
            ]
        )
        == 0
    )

    import trino

    conn = trino.dbapi.connect(
        host="127.0.0.1",
        port=int(os.environ.get("TRINO_PORT", "8080")),
        user="ledgerflow",
        catalog="iceberg",
        schema="bronze",
    )
    cur = conn.cursor()
    for ds, tbl in (
        ("dts_operating_cash", "treasury_dts_operating_cash"),
        ("yield_curve", "treasury_yield_curve"),
    ):
        cur.execute(f"SELECT count(*) FROM {tbl} WHERE _partition = 'year=2025'")
        bronze = cur.fetchone()[0]
        cur.execute(
            "SELECT expected_rows FROM ingest_manifest "
            f"WHERE dataset = '{ds}' AND partition = 'year=2025' AND status = 'ok' "
            "ORDER BY finished_at DESC LIMIT 1"
        )
        assert bronze == cur.fetchone()[0] and bronze > 0
