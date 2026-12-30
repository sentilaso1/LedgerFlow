import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from ledgerflow.ingest import Settings, load_settings
from ledgerflow.ingest import sec as sec_src
from ledgerflow.ingest.fdic import SourceError
from ledgerflow.ingest.http import SizeMismatchError, parse_json_lexical, stream_download

FIXTURES = Path(__file__).parent / "fixtures" / "sec"
DUMMY_CONTACT = "test@example.invalid"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def build_zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, content in members.items():
            zf.writestr(name, content)
    return buf.getvalue()


class FakeZipResponse:
    def __init__(
        self,
        body: bytes,
        *,
        content_length: int | None = None,
        last_modified: str = "Tue, 22 Dec 2026 08:15:43 GMT",
    ):
        self._stream = io.BytesIO(body)
        self.bytes_read = 0
        self.headers = {
            "Last-Modified": last_modified,
            "Content-Length": str(len(body) if content_length is None else content_length),
        }

    def read(self, size: int = -1) -> bytes:
        chunk = self._stream.read(size)
        self.bytes_read += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_member_name_to_cik_and_bucket():
    assert sec_src.parse_member_name("CIK0000320193.json") == ("0000320193", "93")
    assert sec_src.parse_member_name("CIK0000001750.json") == ("0000001750", "50")
    assert sec_src.parse_member_name("nested/CIK0000000000.json") == ("0000000000", "00")
    assert not sec_src.is_paging_member("CIK0000320193.json")

    assert sec_src.is_paging_member("CIK0000320193-submissions-001.json")
    assert sec_src.is_paging_member("nested/CIK0000320193-submissions-120.json")
    assert sec_src.parse_member_name("CIK0000320193-submissions-001.json") is None

    assert sec_src.parse_member_name("placeholder.txt") is None
    assert sec_src.parse_member_name("companyfacts/") is None
    assert sec_src.parse_member_name("CIK123.json") is None

    assert sec_src.normalize_cik(320193) == "0000320193"
    assert sec_src.normalize_cik("1750") == "0000001750"
    assert sec_src.cik_bucket(320193) == "93"
    assert sec_src.cik_bucket("1750") == "50"
    assert sec_src.bucket_partition("93") == "cik_bucket=93"
    assert sec_src.bucket_partition(0) == "cik_bucket=00"

    with pytest.raises(SourceError, match="invalid SEC CIK"):
        sec_src.normalize_cik("ABC123")
    with pytest.raises(SourceError, match="missing SEC CIK"):
        sec_src.normalize_cik(None)


def test_parse_buckets_ranges_and_validation():
    all_b = sec_src.parse_buckets("00-99")
    assert len(all_b) == 100 and all_b[0] == "00" and all_b[-1] == "99"
    assert sec_src.parse_buckets("93,00,05-07,06") == ["00", "05", "06", "07", "93"]
    assert sec_src.parse_buckets("4") == ["04"]

    for bad in ("", "   ", "10-05", "100", "00-100", "aa"):
        with pytest.raises(ValueError):
            sec_src.parse_buckets(bad)


def test_flatten_companyfacts_instants_missing_frame_and_lexical_values():
    apple_raw = fixture_bytes("companyfacts_CIK0000320193.json")
    apple = parse_json_lexical(apple_raw)
    rows = sec_src.flatten_companyfacts(apple)
    assert len(rows) == 7
    assert all(r["cik"] == "0000320193" for r in rows)
    assert all(r["entity_name"] == "Apple Inc." for r in rows)
    assert {r["taxonomy"] for r in rows} == {"dei", "us-gaap"}
    assert {r["unit"] for r in rows} == {"shares", "USD", "USD/shares"}

    shares = next(r for r in rows if r["concept"] == "EntityCommonStockSharesOutstanding")
    assert shares["taxonomy"] == "dei"
    assert shares["start"] is None
    assert shares["end"] == "2023-10-20"
    assert shares["val"] == "15550061000"
    assert shares["fy"] == "2023"
    assert shares["frame"] == "CY2023Q3I"

    assets = [r for r in rows if r["concept"] == "Assets"]
    assert len(assets) == 2
    comp_assets = next(r for r in assets if r["end"] == "2022-09-24")
    curr_assets = next(r for r in assets if r["end"] == "2023-09-30")
    assert comp_assets["start"] is None and comp_assets["frame"] is None
    assert comp_assets["val"] == "352755000000"
    assert curr_assets["start"] is None and curr_assets["frame"] == "CY2023Q3I"
    assert curr_assets["val"] == "352583000000"

    # Trailing zero in JSON (`1.40`) is preserved verbatim as `"1.40"`
    eps_q3 = next(
        r for r in rows if r["concept"] == "EarningsPerShareDiluted" and r["fp"] == "Q3"
    )
    assert eps_q3["start"] == "2024-03-31" and eps_q3["end"] == "2024-06-29"
    assert eps_q3["val"] == "1.40"
    assert eps_q3["accn"] == "0000320193-24-000081"

    # Empty-facts company yields 0 rows without error
    empty_rows = sec_src.flatten_companyfacts(
        {"cik": 999900, "entityName": "EMPTY SHELL CORP", "facts": {}}
    )
    assert empty_rows == []


def test_submissions_zip_skips_paging_members_and_normalizes_fields(tmp_path: Path):
    multi_ticker = json.dumps(
        {
            "cik": "1067983",
            "entityType": "operating",
            "sic": "6331",
            "sicDescription": "Fire, Marine & Casualty Insurance",
            "name": "BERKSHIRE HATHAWAY INC",
            "tickers": ["BRK-A", "BRK-B"],
            "exchanges": ["NYSE", None],
            "category": "Large accelerated filer",
            "fiscalYearEnd": "1231",
            "stateOfIncorporation": "DE",
            "formerNames": [],
        }
    ).encode("utf-8")
    paging_payload = b'{"accessionNumber": ["0000320193-10-000001"]}'
    zip_path = tmp_path / "submissions.zip"
    zip_path.write_bytes(
        build_zip(
            {
                "CIK0000320193.json": fixture_bytes("submissions_CIK0000320193.json"),
                "CIK0000320193-submissions-001.json": paging_payload,
                "CIK0000320193-submissions-002.json": paging_payload,
                "CIK0000001750.json": fixture_bytes("submissions_CIK0000001750.json"),
                "CIK0001067983.json": multi_ticker,
                "placeholder.txt": b"",
            }
        )
    )

    parsed = sec_src.parse_submissions_zip(zip_path)
    assert parsed.companies == 3
    assert parsed.paging_members_skipped == 2
    assert parsed.columns["cik"] == ["0000320193", "0000001750", "0001067983"]
    assert parsed.columns["tickers"] == ["AAPL", "AIR", "BRK-A,BRK-B"]
    assert parsed.columns["exchanges"] == ["Nasdaq", "NYSE", "NYSE"]
    assert parsed.columns["sic"] == ["3571", "3720", "6331"]
    assert parsed.columns["fiscal_year_end"] == ["0926", "0531", "1231"]
    apple_former = json.loads(parsed.columns["former_names"][0] or "[]")
    assert apple_former[0]["name"] == "APPLE COMPUTER INC"
    assert json.loads(parsed.columns["former_names"][2] or "null") == []


def test_user_agent_from_env_and_dotenv_and_error_when_unset(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    missing_env = tmp_path / "missing.env"
    monkeypatch.delenv("SEC_CONTACT_EMAIL", raising=False)

    # Error when unset in both environment and .env
    with pytest.raises(SourceError, match="SEC_CONTACT_EMAIL"):
        sec_src.sec_user_agent(env_file=missing_env)

    # Error when blank / whitespace
    dotenv = tmp_path / ".env"
    dotenv.write_text("SEC_CONTACT_EMAIL=   \n", encoding="utf-8")
    with pytest.raises(SourceError, match="SEC_CONTACT_EMAIL"):
        sec_src.sec_user_agent(env_file=dotenv)

    # Loaded from .env and hidden from Settings repr
    dotenv.write_text(
        f"SEC_CONTACT_EMAIL={DUMMY_CONTACT}\nSEC_LANDING_DIR={tmp_path / 'sec_land'}\n",
        encoding="utf-8",
    )
    settings = load_settings(env_file=dotenv)
    assert DUMMY_CONTACT not in repr(settings)
    assert settings.sec_landing_dir == tmp_path / "sec_land"
    assert sec_src.sec_user_agent(settings) == f"LedgerFlow/0.1 {DUMMY_CONTACT}"

    # Environment variable overrides .env (including explicit empty override)
    monkeypatch.setenv("SEC_CONTACT_EMAIL", "")
    with pytest.raises(SourceError, match="SEC_CONTACT_EMAIL"):
        sec_src.sec_user_agent(load_settings(env_file=dotenv))

    monkeypatch.setenv("SEC_CONTACT_EMAIL", DUMMY_CONTACT)
    assert sec_src.sec_user_agent(env_file=missing_env) == f"LedgerFlow/0.1 {DUMMY_CONTACT}"

    # Header-injection newline rejected without echoing value
    with pytest.raises(SourceError) as exc_info:
        sec_src.sec_user_agent(f"{DUMMY_CONTACT}\r\nX-Test: 1")
    assert DUMMY_CONTACT not in str(exc_info.value)


def test_download_streams_progress_sha256_skips_present_and_size_mismatch_raises(tmp_path: Path):
    raw_zip = build_zip({"CIK0000001750.json": fixture_bytes("companyfacts_CIK0000001750.json")})
    expected_sha = hashlib.sha256(raw_zip).hexdigest()
    ua = sec_src.sec_user_agent(DUMMY_CONTACT)

    seen_requests = []
    responses: list[FakeZipResponse] = []

    def opener(request, timeout):
        seen_requests.append(request)
        resp = FakeZipResponse(raw_zip)
        responses.append(resp)
        return resp

    archive = sec_src.download_sec_zip(
        "companyfacts",
        user_agent=ua,
        landing_dir=tmp_path,
        opener=opener,
        sleep=lambda _: None,
        chunk_size=64,
        progress_every_bytes=128,
        quiet=True,
    )
    assert not archive.skipped
    assert archive.path == tmp_path / "companyfacts" / "20261222" / "companyfacts.zip"
    assert archive.path.read_bytes() == raw_zip
    assert not (archive.path.parent / "companyfacts.zip.part").exists()
    assert archive.size_bytes == len(raw_zip) and archive.wire_bytes == len(raw_zip)
    assert archive.sha256 == expected_sha
    assert archive.source_index == f"companyfacts:20261222:{expected_sha[:12]}"
    assert seen_requests[0].get_header("User-agent") == ua
    assert seen_requests[0].get_header("Accept-encoding") == "identity"

    # Second call with same Last-Modified and Content-Length skips body download
    second = sec_src.download_sec_zip(
        "companyfacts",
        user_agent=ua,
        landing_dir=tmp_path,
        opener=opener,
        sleep=lambda _: None,
        quiet=True,
    )
    assert second.skipped
    assert second.wire_bytes == 0 and second.size_bytes == len(raw_zip)
    assert second.source_index == archive.source_index
    assert responses[1].bytes_read == 0

    # Size mismatch (short read vs Content-Length) unlinks .part and raises
    short_dir = tmp_path / "mismatch"

    def bad_opener(request, timeout):
        return FakeZipResponse(raw_zip, content_length=len(raw_zip) + 50)

    with pytest.raises(SourceError, match="size mismatch"):
        sec_src.download_sec_zip(
            "companyfacts",
            user_agent=ua,
            landing_dir=short_dir,
            opener=bad_opener,
            sleep=lambda _: None,
            retries=2,
            quiet=True,
        )
    dest_mismatch = short_dir / "companyfacts" / "20261222" / "companyfacts.zip"
    assert not dest_mismatch.exists()
    assert not (dest_mismatch.parent / "companyfacts.zip.part").exists()

    with pytest.raises(SizeMismatchError, match="Content-Length"):
        stream_download(
            sec_src.COMPANYFACTS_URL,
            lambda ymd: short_dir / ymd / "cf.zip",
            user_agent=ua,
            opener=lambda req, timeout: FakeZipResponse(raw_zip, content_length=len(raw_zip) - 5),
            sleep=lambda _: None,
            min_interval=0,
        )

    # Progress callback fires at configured byte intervals during chunked streaming
    progress_ticks: list[tuple[int, int]] = []
    prog_dl = stream_download(
        sec_src.COMPANYFACTS_URL,
        lambda ymd: tmp_path / "prog" / ymd / "companyfacts.zip",
        user_agent=ua,
        opener=lambda req, timeout: FakeZipResponse(raw_zip),
        sleep=lambda _: None,
        min_interval=0,
        chunk_size=64,
        progress_every_bytes=128,
        on_progress=lambda done, total: progress_ticks.append((done, total)),
    )
    assert not prog_dl.skipped and len(progress_ticks) >= 1
    assert all(total == len(raw_zip) for _, total in progress_ticks)


def test_sec_cli_validation_and_missing_email_exit_codes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
):
    pytest.importorskip("pyiceberg")
    pytest.importorskip("boto3")
    from ledgerflow.ingest.__main__ import main

    assert main(["sec", "--datasets", "unknown_ds"]) == 2
    assert main(["sec", "--buckets", "99-00"]) == 2

    monkeypatch.setenv("SEC_CONTACT_EMAIL", "")
    assert main(["sec", "--datasets", "companyfacts", "--buckets", "00"]) == 1
    captured = capsys.readouterr()
    assert "SEC_CONTACT_EMAIL" in captured.err


def test_sec_runner_end_to_end_buckets_resume_summary_and_privacy(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    pytest.importorskip("pyarrow")
    pytest.importorskip("pyiceberg")
    pytest.importorskip("boto3")
    from ledgerflow.ingest.__main__ import SecRunner, _finish_sec_run
    from ledgerflow.ingest.landing import Landing

    cf_zip = build_zip(
        {
            "CIK0000000100.json": b'{"cik": 100, "entityName": "EMPTY SHELL CO", "facts": {}}',
            "CIK0000001750.json": fixture_bytes("companyfacts_CIK0000001750.json"),
            "CIK0000320193.json": fixture_bytes("companyfacts_CIK0000320193.json"),
        }
    )
    sub_zip = build_zip(
        {
            "CIK0000001750.json": fixture_bytes("submissions_CIK0000001750.json"),
            "CIK0000320193.json": fixture_bytes("submissions_CIK0000320193.json"),
            "CIK0000320193-submissions-001.json": b'{"older": true}',
        }
    )

    def opener(request, timeout):
        if request.full_url.endswith("companyfacts.zip"):
            return FakeZipResponse(cf_zip)
        return FakeZipResponse(sub_zip)

    class FakeS3:
        def __init__(self):
            self.objects: dict[str, bytes] = {}

        def put_object(self, Bucket, Key, Body, ContentType):
            self.objects[Key] = Body

    class FakeBronze:
        def __init__(self):
            self.manifests: list[dict] = []
            self.partitions: dict[tuple[str, str], object] = {}
            self.tables: dict[str, object] = {}
            self.partition_writes = 0
            self.table_writes = 0

        def manifest_rows(self):
            return list(self.manifests)

        def append_manifest(self, row):
            self.manifests.append(row)

        def replace_partition(self, name, data, column, value):
            assert column == "_partition"
            self.partition_writes += 1
            self.partitions[(name, value)] = data
            return data.num_rows

        def replace_all(self, name, data):
            self.table_writes += 1
            self.tables[name] = data
            return data.num_rows

    settings = Settings(
        iceberg_rest_uri="http://localhost:8181",
        s3_endpoint="http://localhost:8333",
        s3_access_key="k",
        s3_secret_key="s",
        s3_region="us-east-1",
        s3_bucket="lakehouse",
        sec_contact_email=DUMMY_CONTACT,
        sec_landing_dir=tmp_path,
    )
    ua = sec_src.sec_user_agent(settings)
    s3 = FakeS3()
    bronze = FakeBronze()
    runner = SecRunner(
        settings,
        "run_sec_1",
        user_agent=ua,
        landing=Landing(s3, "lakehouse", source="sec"),
        bronze=bronze,
        landing_dir=tmp_path,
        opener=opener,
        sleep=lambda _: None,
    )

    buckets = sec_src.parse_buckets("00,50,93")
    runner.run_companyfacts(buckets, force=False)
    runner.run_submissions(force=False)
    rc = _finish_sec_run(runner, "run_sec_1", 0.0, 0)
    assert rc == 0

    assert bronze.partition_writes == 3 and bronze.table_writes == 1
    t00 = bronze.partitions[("bronze.sec_companyfacts", "cik_bucket=00")]
    t50 = bronze.partitions[("bronze.sec_companyfacts", "cik_bucket=50")]
    t93 = bronze.partitions[("bronze.sec_companyfacts", "cik_bucket=93")]
    assert t00.num_rows == 0 and t50.num_rows == 2 and t93.num_rows == 7
    assert "1.40" in t93["val"].to_pylist()
    assert t93["_partition"].to_pylist() == ["cik_bucket=93"] * 7

    tsub = bronze.tables["bronze.sec_submissions"]
    assert tsub.num_rows == 2
    assert tsub["cik"].to_pylist() == ["0000001750", "0000320193"]

    summary_raw = s3.objects["landing/sec/_manifests/run_sec_1/summary.json"].decode("utf-8")
    summary = json.loads(summary_raw)
    cf_sum = summary["datasets"]["companyfacts"]
    sub_sum = summary["datasets"]["submissions"]
    assert cf_sum["companies"] == 3 and cf_sum["empty_companies"] == 1
    assert cf_sum["bronze"] == 9 and cf_sum["facts_by_taxonomy"] == {"dei": 1, "us-gaap": 8}
    assert cf_sum["buckets_ok"] == 3 and cf_sum["buckets_skipped"] == 0 and cf_sum["buckets_failed"] == 0
    assert sub_sum["companies"] == 2 and sub_sum["paging_members_skipped"] == 1
    assert sub_sum["bronze"] == 2 and sub_sum["buckets_ok"] == 1

    # Resume run skips all unchanged buckets and submissions without rewriting bronze
    runner2 = SecRunner(
        settings,
        "run_sec_2",
        user_agent=ua,
        landing=Landing(s3, "lakehouse", source="sec"),
        bronze=bronze,
        landing_dir=tmp_path,
        opener=opener,
        sleep=lambda _: None,
    )
    runner2.run_companyfacts(buckets, force=False)
    runner2.run_submissions(force=False)
    assert bronze.partition_writes == 3 and bronze.table_writes == 1
    assert runner2.stats["companyfacts"].buckets_skipped == 3
    assert runner2.stats["submissions"].buckets_skipped == 1

    # Privacy check: contact value and User-Agent never appear in S3 manifests/summary or console output
    captured = capsys.readouterr()
    assert DUMMY_CONTACT not in captured.out and DUMMY_CONTACT not in captured.err
    for body in s3.objects.values():
        text = body.decode("utf-8")
        assert DUMMY_CONTACT not in text
        assert "LedgerFlow/0.1" not in text


def test_nonreliance_notices_come_from_current_and_older_pages(tmp_path: Path):
    def filings(*rows: tuple[str, str, str, str]) -> dict:
        return dict(zip(("accessionNumber", "form", "filingDate", "items"), (list(c) for c in zip(*rows, strict=True)), strict=True))

    recent = filings(
        ("0000000001-20-000001", "8-K", "2020-05-01", "4.02,9.01"),
        ("0000000001-20-000002", "8-K/A", "2020-06-01", "4.02"),
        ("0000000001-20-000003", "8-K", "2020-07-01", "5.02"),
        ("0000000001-20-000004", "10-K", "2020-08-01", "4.02"),
        ("0000000001-20-000005", "8-K", "2020-09-01", "14.02"),
    )
    older = filings(("0000000001-09-000001", "8-K", "2009-05-01", "4.02"))
    archive = tmp_path / "submissions" / "20261229" / "submissions.zip"
    archive.parent.mkdir(parents=True)
    archive.write_bytes(build_zip({
        "CIK0000000001.json": json.dumps({"cik": "1", "filings": {"recent": recent}}).encode(),
        "CIK0000000001-submissions-001.json": json.dumps(older).encode(),
        "CIK0000000002.json": json.dumps({"cik": "2", "filings": {"recent": filings(("0-1", "8-K", "2020-01-01", ""))}}).encode(),
    }))
    older_archive = tmp_path / "submissions" / "20261222" / "submissions.zip"
    older_archive.parent.mkdir()
    older_archive.write_bytes(b"")

    data = sec_src.parse_nonreliance_zip(sec_src.newest_local_archive(tmp_path))
    assert (data.members, data.notices) == (3, 3)
    assert data.columns["cik"] == ["0000000001"] * 3
    assert data.columns["filed"] == ["2020-05-01", "2020-06-01", "2009-05-01"]
    assert list(zip(data.pages, data.rows_in_page, strict=True)) == [(0, 0), (0, 1), (1, 0)]
    with pytest.raises(SourceError, match="--datasets submissions"):
        sec_src.newest_local_archive(tmp_path / "empty")
