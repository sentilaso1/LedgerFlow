import io
import json
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import ClassVar
from urllib.parse import parse_qs, urlparse

import pytest

pytest.importorskip("pyarrow")

from ledgerflow.ingest import fdic as fd  # noqa: E402
from ledgerflow.ingest.bronze import (  # noqa: E402
    bronze_schema,
    latest_ok_manifests,
    should_skip,
    to_arrow,
)
from ledgerflow.ingest.http import JsonClient, parse_json_lexical  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "fdic"


def load(name: str):
    return parse_json_lexical((FIXTURES / f"{name}.json").read_bytes())


def test_page_offsets():
    assert fd.page_offsets(0) == []
    assert fd.page_offsets(4640) == [0]
    assert fd.page_offsets(10_000) == [0]
    assert fd.page_offsets(10_001) == [0, 10_000]
    assert fd.page_offsets(185_731) == [i * 10_000 for i in range(19)]


def test_page_url_financials_partition():
    url = fd.page_url(fd.SPECS["financials"], 10_000, extra_filter="REPDTE:20240331")
    assert url.startswith("https://api.fdic.gov/banks/financials?")
    assert "offset=10000" in url and "limit=10000" in url
    assert "sort_by=CERT" in url and "sort_order=ASC" in url
    assert "filters=REPDTE%3A20240331" in url


def test_page_url_history_filter_and_agg_url():
    assert "filters=ORG_ROLE_CDE%3AFI" in fd.page_url(fd.SPECS["history"], 0)
    assert "filters" not in fd.page_url(fd.SPECS["failures"], 0)
    agg = fd.agg_url()
    assert "agg_by=REPDTE" in agg and "limit=0" in agg and "agg_limit=1000" in agg


def test_lexical_values_stay_strings():
    row = load("financials")["data"][0]["data"]
    assert all(v is None or isinstance(v, str) for v in row.values())
    raw = parse_json_lexical(b'{"a": 0.4123092911110595, "b": 232953, "c": null, "d": 1.50}')
    assert raw == {"a": "0.4123092911110595", "b": "232953", "c": None, "d": "1.50"}


def test_page_url_with_fields_and_unchanged_without():
    fin_url = fd.page_url(fd.SPECS["financials"], 10_000, extra_filter="REPDTE:20240331")
    assert fin_url == (
        "https://api.fdic.gov/banks/financials?"
        "limit=10000&offset=10000&sort_by=CERT&sort_order=ASC&filters=REPDTE%3A20240331"
    )
    assert fd.page_url(fd.SPECS["failures"], 0) == (
        "https://api.fdic.gov/banks/failures?limit=10000&offset=0&sort_by=CERT&sort_order=ASC"
    )
    sec_url = fd.page_url(fd.SPECS["securities"], 0, extra_filter="REPDTE:20220930")
    assert sec_url == (
        "https://api.fdic.gov/banks/financials?"
        "limit=10000&offset=0&sort_by=CERT&sort_order=ASC"
        "&filters=REPDTE%3A20220930"
        "&fields=CERT%2CREPDTE%2CSC%2CSCAF%2CSCAA%2CSCHF%2CSCHA%2CSCHTMRES%2CSCEQFV%2CBRO"
    )
    assert fd.SPECS["securities"].table == "bronze.fdic_securities"
    assert fd.ALL_DATASETS[-2:] == ["securities", "branches"]
    assert fd.SECURITIES_FIRST_REPDTE == "19940331"


def test_fixtures_are_real_fdic_responses():
    for name in ("financials", "securities", "institutions", "history", "failures", "financials_agg"):
        meta = load(name)["meta"]
        assert int(meta["total"]) > 0 and meta["index"]["name"]


def test_union_keys_and_null_fill_for_omitted_fields():
    records = fd.records_of(load("institutions"))
    assert len({frozenset(r) for r in records}) > 1, "fixture should show omitted-null key sets"
    data = fd.FetchedDataset("idx", len(records), [fd.FetchedPage(1, b"", records)])
    keys = data.union_keys()
    assert keys == sorted(set().union(*records))
    table = to_arrow([(1, records)], keys, "run1", "idx", datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert table.num_rows == len(records)
    for key in keys:
        col = table[key.lower()].to_pylist()
        assert col == [r.get(key) for r in records]  # missing key -> None


def test_arrow_schema_sorted_lowercase_strings_plus_metadata():
    schema = bronze_schema(["ZIP", "ASSET", "CERT"])
    assert schema.names == ["asset", "cert", "zip", "_run_id", "_ingested_at", "_source_index", "_page", "_row_in_page"]
    assert str(schema.field("asset").type) == "string"
    assert str(schema.field("_ingested_at").type) == "timestamp[us, tz=UTC]"
    assert str(schema.field("_page").type) == "int32"


def test_to_arrow_keeps_exact_lexical_values_and_positions():
    records = fd.records_of(load("financials"))
    keys = sorted(records[0])
    table = to_arrow([(1, records)], keys, "run1", "risview_x", datetime(2026, 1, 1, tzinfo=timezone.utc))
    assert table["_page"].to_pylist() == [1] * len(records)
    assert table["_row_in_page"].to_pylist() == list(range(len(records)))
    assert table["asset"].to_pylist() == [r["ASSET"] for r in records]
    assert table["idt1rwajr"].to_pylist() == [r["IDT1RWAJR"] for r in records]
    assert table["_source_index"].to_pylist() == ["risview_x"] * len(records)


def test_agg_rename_count_to_row_count():
    rows = fd.records_of(load("financials_agg"))
    keys = sorted(rows[0])
    table = to_arrow([(1, rows)], keys, "r", "i", datetime(2026, 1, 1, tzinfo=timezone.utc), {"count": "row_count"})
    assert {"repdte", "row_count", "sum_asset", "sum_liab", "sum_eqtot", "sum_dep"} <= set(table.column_names)
    assert table["row_count"].to_pylist() == [rows[0]["count"]]


class FakeClient:
    """Serves canned payloads in order; mimics JsonClient.get_json."""

    def __init__(self, payloads):
        self.payloads = list(payloads)
        self.urls = []

    def get_json(self, url):
        from ledgerflow.ingest.http import Response

        self.urls.append(url)
        return Response(payload=self.payloads.pop(0), gz_body=b"gz", wire_bytes=2)


def payload(index, total, ids):
    return {"meta": {"total": str(total), "index": {"name": index}}, "data": [{"data": {"ID": i, "CERT": i}} for i in ids]}


def test_fetch_dataset_pages_and_counts(monkeypatch):
    monkeypatch.setattr(fd, "page_offsets", lambda total, page_size=2: [0, 2])
    client = FakeClient([payload("i1", 3, ["a", "b"]), payload("i1", 3, ["c"])])
    data = fd.fetch_dataset(client, fd.SPECS["failures"])
    assert data.landed_rows == 3 and [p.number for p in data.pages] == [1, 2]
    assert data.wire_bytes == 4 and len(client.urls) == 2


def test_fetch_dataset_rejects_wrong_row_count(monkeypatch):
    client = FakeClient([payload("i1", 3, ["a", "b"])] * 2)  # refetched once, then fails
    with pytest.raises(fd.SourceError, match="source says 3"):
        fd.fetch_dataset(client, fd.SPECS["failures"])


def test_fetch_dataset_rejects_duplicate_ids():
    client = FakeClient([payload("i1", 2, ["a", "a"])] * 2)
    with pytest.raises(fd.SourceError, match="distinct IDs"):
        fd.fetch_dataset(client, fd.SPECS["failures"])


def test_snapshot_change_restarts_then_fails(monkeypatch):
    monkeypatch.setattr(fd, "page_offsets", lambda total, page_size=2: [0, 2])
    bad = [payload("i1", 3, ["a", "b"]), payload("i2", 3, ["c"])]
    with pytest.raises(fd.SourceError, match="source changed"):
        fd.fetch_dataset(FakeClient(bad + bad), fd.SPECS["failures"])
    good = [payload("i2", 3, ["a", "b"]), payload("i2", 3, ["c"])]
    data = fd.fetch_dataset(FakeClient(bad + good), fd.SPECS["failures"])
    assert data.source_index == "i2" and data.landed_rows == 3


def test_resume_decision():
    done = {"source_index": "i1", "expected_rows": 4640}
    assert should_skip(done, "i1", 4640)
    assert not should_skip(done, "i2", 4640)  # new snapshot
    assert not should_skip(done, "i1", 4641)  # row count changed
    assert not should_skip(done, "i1", 4640, force=True)
    assert not should_skip(None, "i1", 4640)


def test_latest_ok_manifest_ignores_failed_and_picks_newest():
    t = lambda h: datetime(2026, 1, 1, h, tzinfo=timezone.utc)  # noqa: E731
    rows = [
        {"dataset": "financials", "partition": "p", "status": "ok", "finished_at": t(1), "source_index": "old"},
        {"dataset": "financials", "partition": "p", "status": "ok", "finished_at": t(2), "source_index": "new"},
        {"dataset": "financials", "partition": "p", "status": "failed", "finished_at": t(3), "source_index": "x"},
    ]
    assert latest_ok_manifests(rows)[("financials", "p")]["source_index"] == "new"


def test_key_set_difference_only_warns_for_uniform_datasets(caplog):
    page = {"meta": {"total": "2", "index": {"name": "i"}},
            "data": [{"data": {"ID": "a", "X": "1"}}, {"data": {"ID": "b", "X": "1", "Y": "2"}}]}
    with caplog.at_level("WARNING"):
        data = fd.fetch_dataset(FakeClient([page]), fd.SPECS["failures"])
    assert data.union_keys() == ["ID", "X", "Y"]
    assert "key set differs" in caplog.text


class FakeLanding:
    def __init__(self):
        self.pages = []
        self.jsons = {}

    def put_page(self, dataset, partition, number, gz_body, *, ext="json"):
        self.pages.append((dataset, partition, number, ext))

    def put_json(self, key, doc):
        self.jsons[key] = doc


class FakeBronze:
    def __init__(self, manifests=None):
        self.manifests = list(manifests or [])
        self.partitions = {}

    def manifest_rows(self):
        return list(self.manifests)

    def append_manifest(self, row):
        self.manifests.append(row)

    def replace_partition(self, name, arrow, col, val):
        self.partitions[(name, col, val)] = arrow
        return arrow.num_rows

    def replace_all(self, name, arrow):
        self.partitions[(name, None, None)] = arrow
        return arrow.num_rows


def _securities_page(repdte: str, index: str = "risview_20261119164126"):
    base = load("securities")
    rec = dict(base["data"][0]["data"])
    rec["REPDTE"] = repdte
    rec["ID"] = f"{rec['CERT']}_{repdte}"
    return {"meta": {"total": "1", "index": {"name": index}}, "data": [{"data": rec, "score": "0"}]}


def test_securities_start_date_filter():
    from ledgerflow.ingest.__main__ import Runner

    agg_rows = [
        {"REPDTE": "19840331", "count": "1", "_index": "risview_20261119164126"},
        {"REPDTE": "19931231", "count": "1", "_index": "risview_20261119164126"},
        {"REPDTE": "19940331", "count": "1", "_index": "risview_20261119164126"},
        {"REPDTE": "20220930", "count": "1", "_index": "risview_20261119164126"},
    ]
    client = FakeClient([_securities_page("19940331"), load("securities")])
    landing, bronze = FakeLanding(), FakeBronze()
    runner = Runner(None, "run-sec", client=client, landing=landing, bronze=bronze)  # type: ignore[arg-type]

    runner.run_partitioned("securities", agg_rows, "19840331", "99991231", workers=1, force=False)

    assert len(client.urls) == 2
    assert "REPDTE%3A19940331" in client.urls[0]
    assert "REPDTE%3A20220930" in client.urls[1]
    assert set(bronze.partitions) == {
        ("bronze.fdic_securities", "repdte", "19940331"),
        ("bronze.fdic_securities", "repdte", "20220930"),
    }
    tbl = bronze.partitions[("bronze.fdic_securities", "repdte", "20220930")]
    assert tbl["schf"].to_pylist() == ["77367000"]
    assert tbl["scha"].to_pylist() == ["93292000"]

    # Range strictly before 19940331 loads nothing for securities without error.
    pre94_client = FakeClient([])
    pre94_runner = Runner(
        None,  # type: ignore[arg-type]
        "run-pre94",
        client=pre94_client,
        landing=FakeLanding(),
        bronze=FakeBronze(),
    )
    pre94_runner.run_partitioned("securities", agg_rows, "19840331", "19931231", workers=1, force=False)
    assert pre94_client.urls == []
    assert pre94_runner.stats["securities"].failed == 0


def test_securities_skip_logic_keys_on_securities_partition():
    from ledgerflow.ingest.__main__ import Runner

    idx = "risview_20261119164126"
    agg_rows = [{"REPDTE": "20220930", "count": "1", "_index": idx}]
    # An ok manifest for ("financials", "repdte=20220930") must NOT cause "securities" to skip.
    bronze = FakeBronze(
        manifests=[
            {
                "dataset": "financials",
                "partition": "repdte=20220930",
                "source_index": idx,
                "expected_rows": 1,
                "status": "ok",
                "finished_at": datetime(2026, 1, 1, 1, tzinfo=timezone.utc),
            }
        ]
    )

    c1 = FakeClient([load("securities")])
    r1 = Runner(None, "r1", client=c1, landing=FakeLanding(), bronze=bronze)  # type: ignore[arg-type]
    r1.run_partitioned("securities", agg_rows, "20220930", "20220930", workers=1, force=False)
    assert r1.stats["securities"].skipped == 0
    assert r1.stats["securities"].bronze == 1
    assert len(c1.urls) == 1
    assert any(
        m["dataset"] == "securities" and m["partition"] == "repdte=20220930" and m["status"] == "ok"
        for m in bronze.manifests
    )

    # Now ("securities", "repdte=20220930") is recorded ok: next run skips unless forced.
    c2 = FakeClient([])
    r2 = Runner(None, "r2", client=c2, landing=FakeLanding(), bronze=bronze)  # type: ignore[arg-type]
    r2.run_partitioned("securities", agg_rows, "20220930", "20220930", workers=1, force=False)
    assert r2.stats["securities"].skipped == 1
    assert r2.stats["securities"].bronze == 0
    assert c2.urls == []

    c3 = FakeClient([load("securities")])
    r3 = Runner(None, "r3", client=c3, landing=FakeLanding(), bronze=bronze)  # type: ignore[arg-type]
    r3.run_partitioned("securities", agg_rows, "20220930", "20220930", workers=1, force=True)
    assert r3.stats["securities"].skipped == 0
    assert r3.stats["securities"].bronze == 1


def test_cli_fetches_agg_when_only_securities_requested(monkeypatch):
    from ledgerflow.ingest import __main__ as ingest_main

    idx = "risview_20261119164126"
    agg_payload = {
        "meta": {"total": "1", "index": {"name": idx}},
        "data": [{"data": {"REPDTE": "20220930", "count": "1"}}],
    }
    client = FakeClient([agg_payload, load("securities")])
    landing, bronze = FakeLanding(), FakeBronze()

    monkeypatch.setattr(ingest_main, "load_settings", lambda: None)
    orig_runner = ingest_main.Runner
    monkeypatch.setattr(
        ingest_main,
        "Runner",
        lambda settings, run_id, source="fdic": orig_runner(
            settings, run_id, client=client, source=source, landing=landing, bronze=bronze
        ),
    )

    rc = ingest_main.main(
        ["fdic", "--datasets", "securities", "--repdte-from", "20220930", "--repdte-to", "20220930"]
    )
    assert rc == 0
    assert len(client.urls) == 2
    assert "agg_by=REPDTE" in client.urls[0]
    assert "fields=CERT%2CREPDTE" in client.urls[1]
    assert ("bronze.fdic_securities", "repdte", "20220930") in bronze.partitions


def _branches_page(
    year: int, uninumbrs: list[int], *, total: int | None = None, index: str = "sod_20261001"
):
    records = [
        {
            "data": {
                "ID": f"{u}_{year}",
                "CERT": 3511,
                "YEAR": year,
                "BRNUM": i,
                "UNINUMBR": u,
                "DEPSUMBR": 1000 * (i + 1),
            },
            "score": 0,
        }
        for i, u in enumerate(uninumbrs)
    ]
    row_total = len(uninumbrs) if total is None else total
    return {"meta": {"total": str(row_total), "index": {"name": index}}, "data": records}


def test_branches_page_url_and_fetch_count():
    spec = fd.SPECS["branches"]
    assert spec.table == "bronze.fdic_branches"
    assert spec.endpoint == "sod"
    assert spec.sort_by == "CERT"
    assert spec.partitioned is True and spec.uniform_keys is True
    assert fd.BRANCHES_FIRST_YEAR == 1994

    expected_fields = (
        "CERT%2CYEAR%2CBRNUM%2CUNINUMBR%2CNAMEFULL%2CNAMEBR%2CCITYBR%2CSTALPBR"
        "%2CSTCNTYBR%2CCNTYNAMB%2CZIPBR%2CBRSERTYP%2CBKMO%2CDEPSUMBR%2CDEPSUM%2CASSET"
        "%2CRSSDID%2CRSSDHCR%2CNAMEHCR%2CSIMS_LATITUDE%2CSIMS_LONGITUDE"
    )
    assert fd.page_url(spec, 0, extra_filter="YEAR:2024") == (
        "https://api.fdic.gov/banks/sod?"
        "limit=10000&offset=0&sort_by=CERT&sort_order=ASC"
        f"&filters=YEAR%3A2024&fields={expected_fields}"
    )

    client = FakeClient([_branches_page(2024, [101], total=78500, index="sod_20261001")])
    source_index, total = fd.fetch_count(client, spec, "YEAR:2024")
    assert source_index == "sod_20261001" and total == 78500
    assert len(client.urls) == 1
    assert "limit=1&offset=0" in client.urls[0] and "filters=YEAR%3A2024" in client.urls[0]


def test_default_datasets_include_branches(monkeypatch):
    from ledgerflow.ingest import __main__ as ingest_main

    assert fd.ALL_DATASETS[-1] == "branches"
    assert not hasattr(fd, "OPTIONAL_DATASETS")

    branches_calls = []
    monkeypatch.setattr(ingest_main, "load_settings", lambda: None)
    orig_runner = ingest_main.Runner

    def make_default_runner(settings, run_id, source="fdic"):
        r = orig_runner(
            settings,
            run_id,
            client=FakeClient([]),
            source=source,
            landing=FakeLanding(),
            bronze=FakeBronze(),
        )
        agg = [{"REPDTE": "20240331", "count": "1", "_index": "i"}]
        monkeypatch.setattr(r, "run_agg", lambda write: agg)
        monkeypatch.setattr(r, "run_whole", lambda spec: None)
        monkeypatch.setattr(r, "run_partitioned", lambda *a, **kw: None)
        monkeypatch.setattr(r, "run_branches", lambda *a, **kw: branches_calls.append((a, kw)))
        return r

    monkeypatch.setattr(ingest_main, "Runner", make_default_runner)
    assert ingest_main.main(["fdic"]) == 0
    assert len(branches_calls) == 1
    assert branches_calls[0][0][0] == fd.BRANCHES_FIRST_YEAR

    # Requesting branches explicitly via CLI works without fetching financials_agg.
    client = FakeClient([_branches_page(2024, [101], total=1), _branches_page(2024, [101])])
    landing, bronze = FakeLanding(), FakeBronze()
    monkeypatch.setattr(
        ingest_main,
        "Runner",
        lambda settings, run_id, source="fdic": orig_runner(
            settings, run_id, client=client, source=source, landing=landing, bronze=bronze
        ),
    )
    rc = ingest_main.main(
        ["fdic", "--datasets", "branches", "--year-from", "2024", "--year-to", "2024", "--workers", "1"]
    )
    assert rc == 0
    assert len(client.urls) == 2 and all("/sod?" in u for u in client.urls)
    assert ("bronze.fdic_branches", "year", "2024") in bronze.partitions


def test_branches_one_partition_per_year():
    from ledgerflow.ingest.__main__ import Runner

    client = FakeClient(
        [
            _branches_page(2023, [101], total=2),
            _branches_page(2023, [101, 102]),
            _branches_page(2024, [201], total=1),
            _branches_page(2024, [201]),
        ]
    )
    landing, bronze = FakeLanding(), FakeBronze()
    runner = Runner(None, "run-br", client=client, landing=landing, bronze=bronze)  # type: ignore[arg-type]

    runner.run_branches(2023, 2024, workers=1, force=False)

    assert len(client.urls) == 4
    assert "limit=1&" in client.urls[0] and "filters=YEAR%3A2023" in client.urls[0]
    assert "limit=10000&" in client.urls[1] and "filters=YEAR%3A2023" in client.urls[1]
    assert "limit=1&" in client.urls[2] and "filters=YEAR%3A2024" in client.urls[2]
    assert "limit=10000&" in client.urls[3] and "filters=YEAR%3A2024" in client.urls[3]

    assert set(bronze.partitions) == {
        ("bronze.fdic_branches", "year", "2023"),
        ("bronze.fdic_branches", "year", "2024"),
    }
    assert landing.pages == [
        ("branches", "year=2023", 1, "json"),
        ("branches", "year=2024", 1, "json"),
    ]
    tbl_2023 = bronze.partitions[("bronze.fdic_branches", "year", "2023")]
    tbl_2024 = bronze.partitions[("bronze.fdic_branches", "year", "2024")]
    assert str(tbl_2023.schema.field("year").type) == "string"
    assert tbl_2023["year"].to_pylist() == ["2023", "2023"]
    assert tbl_2024["year"].to_pylist() == ["2024"]
    assert "_partition" not in tbl_2023.column_names
    assert runner.stats["branches"].bronze == 3 and runner.stats["branches"].failed == 0


def test_branches_skip_when_unchanged():
    from ledgerflow.ingest.__main__ import Runner

    bronze = FakeBronze()
    c1 = FakeClient([_branches_page(2024, [101], total=2), _branches_page(2024, [101, 102])])
    r1 = Runner(None, "r1", client=c1, landing=FakeLanding(), bronze=bronze)  # type: ignore[arg-type]
    r1.run_branches(2024, 2024, workers=1, force=False)
    assert r1.stats["branches"].bronze == 2 and r1.stats["branches"].skipped == 0

    # Same snapshot index and row count -> skipped after the limit=1 count probe.
    c2 = FakeClient([_branches_page(2024, [101], total=2)])
    r2 = Runner(None, "r2", client=c2, landing=FakeLanding(), bronze=bronze)  # type: ignore[arg-type]
    r2.run_branches(2024, 2024, workers=1, force=False)
    assert len(c2.urls) == 1 and "limit=1&" in c2.urls[0]
    assert r2.stats["branches"].skipped == 1 and r2.stats["branches"].bronze == 0

    # Force reloads even when snapshot and count match.
    c3 = FakeClient([_branches_page(2024, [101], total=2), _branches_page(2024, [101, 102])])
    r3 = Runner(None, "r3", client=c3, landing=FakeLanding(), bronze=bronze)  # type: ignore[arg-type]
    r3.run_branches(2024, 2024, workers=1, force=True)
    assert len(c3.urls) == 2 and r3.stats["branches"].skipped == 0 and r3.stats["branches"].bronze == 2


def test_branches_empty_newest_year_is_no_failure(capsys):
    from ledgerflow.ingest.__main__ import Runner

    client = FakeClient(
        [
            _branches_page(2025, [101], total=1),
            _branches_page(2025, [101]),
            _branches_page(2026, [], total=0),
        ]
    )
    bronze = FakeBronze()
    runner = Runner(
        None,  # type: ignore[arg-type]
        "run-newest",
        client=client,
        landing=FakeLanding(),
        bronze=bronze,
    )

    runner.run_branches(2025, 2026, workers=1, force=False)

    assert len(client.urls) == 3
    assert set(bronze.partitions) == {("bronze.fdic_branches", "year", "2025")}
    assert runner.stats["branches"].failed == 0
    assert runner.stats["branches"].skipped == 1
    assert runner.stats["branches"].bronze == 1
    out = capsys.readouterr().out
    assert "2026" in out and "skipped" in out


def test_branches_empty_older_year_is_failure(capsys, monkeypatch):
    from ledgerflow.ingest import __main__ as ingest_main
    from ledgerflow.ingest.__main__ import Runner

    client = FakeClient(
        [
            _branches_page(2024, [], total=0),
            _branches_page(2025, [101], total=1),
            _branches_page(2025, [101]),
        ]
    )
    bronze = FakeBronze()
    runner = Runner(
        None,  # type: ignore[arg-type]
        "run-older",
        client=client,
        landing=FakeLanding(),
        bronze=bronze,
    )

    runner.run_branches(2024, 2025, workers=1, force=False)

    assert runner.stats["branches"].failed == 1
    assert any("2024" in f for f in runner.stats["branches"].failures)
    assert set(bronze.partitions) == {("bronze.fdic_branches", "year", "2025")}
    assert "FAILED" in capsys.readouterr().err

    # CLI exits non-zero when an older year returns 0 rows.
    cli_client = FakeClient(
        [
            _branches_page(2024, [], total=0),
            _branches_page(2025, [101], total=1),
            _branches_page(2025, [101]),
        ]
    )
    monkeypatch.setattr(ingest_main, "load_settings", lambda: None)
    orig_runner = ingest_main.Runner
    monkeypatch.setattr(
        ingest_main,
        "Runner",
        lambda settings, run_id, source="fdic": orig_runner(
            settings,
            run_id,
            client=cli_client,
            source=source,
            landing=FakeLanding(),
            bronze=FakeBronze(),
        ),
    )
    rc = ingest_main.main(
        ["fdic", "--datasets", "branches", "--year-from", "2024", "--year-to", "2025", "--workers", "1"]
    )
    assert rc == 1


def test_branches_row_of_another_year_is_failure():
    from ledgerflow.ingest.__main__ import Runner

    client = FakeClient([_branches_page(2024, [101], total=1), _branches_page(2023, [101])])
    bronze = FakeBronze()
    runner = Runner(None, "run-wrong", client=client, landing=FakeLanding(), bronze=bronze)  # type: ignore[arg-type]

    runner.run_branches(2024, 2024, workers=1, force=False)

    assert runner.stats["branches"].failed == 1
    assert bronze.partitions == {}


def test_pages_arrive_in_order_and_never_more_than_four_at_once(monkeypatch):
    monkeypatch.setattr(fd, "page_offsets", lambda total: list(range(0, total, 2)))
    lock, open_now, most = threading.Lock(), 0, 0

    class Reply(io.BytesIO):
        headers: ClassVar[dict[str, str]] = {}

    def opener(request, timeout):
        nonlocal open_now, most
        offset = int(parse_qs(urlparse(request.full_url).query)["offset"][0])
        with lock:
            open_now += 1
            most = max(most, open_now)
        time.sleep(0.03 if offset % 4 else 0.005)  # later pages overtake earlier ones
        with lock:
            open_now -= 1
        rows = [{"data": {"ID": f"r{i}"}} for i in range(offset, offset + 2)]
        return Reply(json.dumps({"meta": {"total": 40, "index": {"name": "i1"}}, "data": rows}).encode())

    client = JsonClient(opener=opener, min_interval=0.0)
    with ThreadPoolExecutor(3) as pool:  # three datasets at the same time
        for data in pool.map(lambda _: fd.fetch_dataset(client, fd.SPECS["failures"]), range(3)):
            assert [r["ID"] for page in data.pages for r in page.records] == [f"r{i}" for i in range(40)]
            assert [page.number for page in data.pages] == list(range(1, 21))
    assert 1 < most <= 4
