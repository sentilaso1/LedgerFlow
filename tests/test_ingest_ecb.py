import gzip
import io
import os
from datetime import datetime, timezone
from pathlib import Path

import pytest

from ledgerflow.ingest import USER_AGENT
from ledgerflow.ingest import ecb as ecb_src
from ledgerflow.ingest.fdic import SourceError
from ledgerflow.ingest.http import JsonClient, Response
from ledgerflow.ingest.landing import manifest_key, page_key, summary_key

FIXTURES = Path(__file__).parent / "fixtures" / "ecb"


def load_csv(name: str = "fx_daily") -> str:
    return (FIXTURES / f"{name}.csv").read_text(encoding="utf-8")


class FakeHttpResponse(io.BytesIO):
    def __init__(self, body: bytes, gzipped: bool):
        super().__init__(body)
        self.headers = {"Content-Encoding": "gzip"} if gzipped else {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_ecb_url_and_landing_keys():
    assert ecb_src.fx_daily_url() == (
        "https://data-api.ecb.europa.eu/service/data/EXR/D..EUR.SP00.A?format=csvdata&detail=dataonly"
    )
    assert page_key(ecb_src.DATASET_NAME, "all", 1, source="ecb", ext="csv") == (
        "landing/ecb/fx_daily/all/page=00001.csv.gz"
    )
    assert manifest_key("run1", ecb_src.DATASET_NAME, "all", source="ecb") == (
        "landing/ecb/_manifests/run1/fx_daily/all.json"
    )
    assert summary_key("run1", source="ecb") == "landing/ecb/_manifests/run1/summary.json"


def test_ecb_csv_parsing_and_arrow_bronze():
    pytest.importorskip("pyarrow")
    from ledgerflow.ingest.bronze import to_arrow

    data = ecb_src.parse_fx_daily(load_csv(), gz_body=b"gz", wire_bytes=120)
    assert data.expected_rows == 6
    assert data.landed_rows == 6
    assert data.distinct_ids == 6
    assert data.source_index == "EXR/D..EUR.SP00.A@max_time_period=1999-12-31"
    assert set(data.union_keys()) == set(ecb_src.REQUIRED_COLUMNS)

    arrow = to_arrow(
        [(1, data.pages[0].records)],
        data.union_keys(),
        "run_ecb",
        data.source_index,
        datetime(2026, 12, 22, tzinfo=timezone.utc),
    )
    assert arrow.num_rows == 6
    # Trailing zeros and empty holiday observations stay exact source strings
    assert arrow["obs_value"].to_pylist() == ["1.6168", "0.71110", "133.73", "1.1789", "1.1790", ""]
    assert arrow["currency"].to_pylist() == ["CHF", "GBP", "JPY", "USD", "USD", "USD"]


def test_ecb_duplicate_key_time_period_rejected():
    csv_text = load_csv() + "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,1999-01-04,1.1789\n"
    with pytest.raises(SourceError, match=r"duplicate \(key, time_period\)"):
        ecb_src.parse_fx_daily(csv_text)


def test_ecb_validation_rejects_bad_schema_or_dates():
    with pytest.raises(SourceError, match="missing columns"):
        ecb_src.parse_fx_daily("KEY,TIME_PERIOD,OBS_VALUE\nEXR.D.USD.EUR.SP00.A,1999-01-04,1.1789\n")

    bad_date = (
        "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n"
        "EXR.D.USD.EUR.SP00.A,D,USD,EUR,SP00,A,04/01/1999,1.1789\n"
    )
    with pytest.raises(SourceError, match="invalid ISO time_period"):
        ecb_src.parse_fx_daily(bad_date)

    blank_key = (
        "KEY,FREQ,CURRENCY,CURRENCY_DENOM,EXR_TYPE,EXR_SUFFIX,TIME_PERIOD,OBS_VALUE\n"
        ",D,USD,EUR,SP00,A,1999-01-04,1.1789\n"
    )
    with pytest.raises(SourceError, match="blank key/currency/time_period"):
        ecb_src.parse_fx_daily(blank_key)


def test_http_get_text_gzip_and_user_agent():
    raw_csv = load_csv().encode("utf-8")
    wire = gzip.compress(raw_csv)
    seen = []

    def opener(request, timeout):
        seen.append(request)
        return FakeHttpResponse(wire, gzipped=True)

    client = JsonClient(opener=opener, sleep=lambda s: None, min_interval=0)
    data = ecb_src.fetch_fx_daily(client)
    assert data.landed_rows == 6
    assert data.pages[0].gz_body == wire and data.wire_bytes == len(wire)
    assert seen[0].get_header("User-agent") == USER_AGENT
    assert seen[0].get_header("Accept-encoding") == "gzip"


def test_runner_ecb_loads_and_skips_when_unchanged():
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
        def __init__(self):
            self.manifests: list[dict] = []
            self.writes = 0

        def manifest_rows(self):
            return list(self.manifests)

        def append_manifest(self, row):
            self.manifests.append(row)

        def replace_all(self, name, data):
            assert name == "bronze.ecb_fx_daily"
            self.writes += 1
            return data.num_rows

    class CannedTextClient:
        def get_text(self, url: str, accept: str = "*/*") -> Response:
            raw = load_csv().encode("utf-8")
            return Response(payload=load_csv(), gz_body=gzip.compress(raw), wire_bytes=len(raw))

    s3 = FakeS3()
    bronze = FakeBronze()
    runner = object.__new__(Runner)
    runner.run_id = "run_ecb_1"
    runner.source = "ecb"
    runner.client = CannedTextClient()
    runner.landing = Landing(s3, "lakehouse", source="ecb")
    runner.bronze = bronze
    runner.stats = {}

    runner.run_ecb(force=False)
    assert bronze.writes == 1 and runner.stats["fx_daily"].bronze == 6
    assert "landing/ecb/fx_daily/all/page=00001.csv.gz" in s3.objects

    # Second run without --force skips because expected_rows and source_index match
    runner.stats = {}
    runner.run_ecb(force=False)
    assert bronze.writes == 1 and runner.stats["fx_daily"].skipped == 1

    # With --force it reloads
    runner.stats = {}
    runner.run_ecb(force=True)
    assert bronze.writes == 2 and runner.stats["fx_daily"].bronze == 6


@pytest.mark.integration
def test_ecb_end_to_end():
    """Needs the running stack (make up) and network access to the ECB SDMX API."""
    pytest.importorskip("pyiceberg")
    from ledgerflow.ingest.__main__ import main

    assert main(["ecb", "--force"]) == 0

    import trino

    conn = trino.dbapi.connect(
        host="127.0.0.1",
        port=int(os.environ.get("TRINO_PORT", "8080")),
        user="ledgerflow",
        catalog="iceberg",
        schema="bronze",
    )
    cur = conn.cursor()
    cur.execute("SELECT count(*) FROM ecb_fx_daily")
    bronze = cur.fetchone()[0]
    cur.execute(
        "SELECT expected_rows FROM ingest_manifest "
        "WHERE dataset = 'fx_daily' AND partition = 'all' AND status = 'ok' "
        "ORDER BY finished_at DESC LIMIT 1"
    )
    assert bronze == cur.fetchone()[0] and bronze > 0
