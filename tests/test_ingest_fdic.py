from datetime import datetime, timezone
from pathlib import Path

import pytest

pytest.importorskip("pyarrow")

from ledgerflow.ingest import fdic as fd  # noqa: E402
from ledgerflow.ingest.bronze import (  # noqa: E402
    bronze_schema,
    latest_ok_manifests,
    should_skip,
    to_arrow,
)
from ledgerflow.ingest.http import parse_json_lexical  # noqa: E402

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


def test_fixtures_are_real_fdic_responses():
    for name in ("financials", "institutions", "history", "failures", "financials_agg"):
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
