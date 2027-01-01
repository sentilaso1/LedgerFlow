"""FDIC BankFind datasets: URL building, paging, and parsing into row dictionaries."""

import logging
import math
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlencode

from ledgerflow.ingest.http import JsonClient, Response

log = logging.getLogger("ledgerflow.ingest")

BASE_URL = "https://api.fdic.gov/banks"
PAGE_SIZE = 10_000
PAGE_WORKERS = 4
SECURITIES_FIRST_REPDTE = "19940331"  # fair values start with 1994
BRANCHES_FIRST_YEAR = 1994


class SourceError(RuntimeError):
    """The source data violated an expectation (count, snapshot, paging)."""


@dataclass(frozen=True)
class DatasetSpec:
    name: str  # short name, also the bronze table suffix: bronze.fdic_<name>
    endpoint: str
    filters: str = ""
    sort_by: str = "CERT"  # /financials: unique within a report date; ID is not sortable on any endpoint
    partitioned: bool = False  # True: one partition per REPDTE
    uniform_keys: bool = False  # True: every record is expected to carry the same keys
    fields: str = ""

    @property
    def table(self) -> str:
        return f"bronze.fdic_{self.name}"


SPECS: dict[str, DatasetSpec] = {
    "financials": DatasetSpec("financials", "financials", partitioned=True, uniform_keys=True),
    "securities": DatasetSpec(
        "securities",
        "financials",
        partitioned=True,
        uniform_keys=True,
        fields="CERT,REPDTE,SC,SCAF,SCAA,SCHF,SCHA,SCHTMRES,SCEQFV,BRO",
    ),
    "branches": DatasetSpec(
        "branches",
        "sod",
        partitioned=True,
        uniform_keys=True,
        fields=(
            "CERT,YEAR,BRNUM,UNINUMBR,NAMEFULL,NAMEBR,CITYBR,STALPBR,STCNTYBR,CNTYNAMB,"
            "ZIPBR,BRSERTYP,BKMO,DEPSUMBR,DEPSUM,ASSET,RSSDID,RSSDHCR,NAMEHCR,"
            "SIMS_LATITUDE,SIMS_LONGITUDE"
        ),
    ),
    "institutions": DatasetSpec("institutions", "institutions"),
    "history": DatasetSpec("history", "history", filters="ORG_ROLE_CDE:FI"),
    "failures": DatasetSpec("failures", "failures", uniform_keys=True),
}
AGG_NAME = "financials_agg"
ALL_DATASETS = [
    "financials_agg",
    "institutions",
    "history",
    "failures",
    "financials",
    "securities",
    "branches",
]


def page_offsets(total: int, page_size: int = PAGE_SIZE) -> list[int]:
    """Offsets of every page needed to read `total` rows."""
    if total < 0:
        raise ValueError("total must be >= 0")
    return [i * page_size for i in range(math.ceil(total / page_size))]


def page_url(
    spec: DatasetSpec, offset: int, limit: int = PAGE_SIZE, extra_filter: str = "", base_url: str = BASE_URL
) -> str:
    filters = " AND ".join(f for f in (spec.filters, extra_filter) if f)
    params = {"limit": limit, "offset": offset, "sort_by": spec.sort_by, "sort_order": "ASC"}
    if filters:
        params["filters"] = filters
    if spec.fields:
        params["fields"] = spec.fields
    return f"{base_url}/{spec.endpoint}?{urlencode(params)}"


def agg_url(base_url: str = BASE_URL) -> str:
    params = {
        "limit": 0,
        "agg_by": "REPDTE",
        "agg_sum_fields": "ASSET,LIAB,EQTOT,DEP",
        "agg_limit": 1000,
    }
    return f"{base_url}/financials?{urlencode(params)}"


def records_of(payload: dict[str, Any]) -> list[dict[str, Any]]:
    return [item["data"] for item in payload["data"]]


@dataclass
class FetchedPage:
    number: int  # 1-based, matches page=<n> in the landing file name
    gz_body: bytes
    records: list[dict[str, Any]]


@dataclass
class FetchedDataset:
    source_index: str
    expected_rows: int
    pages: list[FetchedPage] = field(default_factory=list)
    wire_bytes: int = 0
    distinct_ids: int = 0  # distinct record IDs seen; must equal landed_rows (completeness check)

    @property
    def landed_rows(self) -> int:
        return sum(len(p.records) for p in self.pages)

    def union_keys(self) -> list[str]:
        keys: set[str] = set()
        for page in self.pages:
            for rec in page.records:
                keys.update(rec)
        return sorted(keys)


def _read_page(resp: Response) -> tuple[str, int, list[dict[str, Any]]]:
    payload = resp.payload
    if "errors" in payload or "meta" not in payload:
        raise SourceError(f"unexpected API response: {str(payload)[:300]}")
    return payload["meta"]["index"]["name"], int(payload["meta"]["total"]), records_of(payload)


def fetch_dataset(
    client: JsonClient, spec: DatasetSpec, extra_filter: str = "", base_url: str = BASE_URL, attempts: int = 2
) -> FetchedDataset:
    """Fetch every page of one dataset (or one partition). Restarts if the source snapshot changes."""
    last: SourceError | None = None
    for _ in range(attempts):
        try:
            return _fetch_once(client, spec, extra_filter, base_url)
        except SourceError as exc:  # snapshot change, short read, or duplicate rows: refetch once
            last = exc
            log.warning("%s %s: %s; refetching", spec.name, extra_filter, exc)
    raise last or SourceError("fetch failed")


def _fetch_once(client: JsonClient, spec: DatasetSpec, extra_filter: str, base_url: str) -> FetchedDataset:
    first = client.get_json(page_url(spec, 0, extra_filter=extra_filter, base_url=base_url))
    index, total, records = _read_page(first)
    if total == 0:
        raise SourceError(f"{spec.name} {extra_filter}: source reports 0 rows")
    data = FetchedDataset(source_index=index, expected_rows=total, wire_bytes=first.wire_bytes)
    data.pages.append(FetchedPage(1, first.gz_body, records))

    def get(offset: int) -> Response:
        return client.get_json(page_url(spec, offset, extra_filter=extra_filter, base_url=base_url))

    offsets = page_offsets(total)[1:]
    with ThreadPoolExecutor(max_workers=PAGE_WORKERS) as pool:  # the order of the pages is kept
        responses = list(pool.map(get, offsets))
    for number, resp in enumerate(responses, start=2):
        page_index, page_total, page_records = _read_page(resp)
        if page_index != index or page_total != total:
            raise SourceError(f"source changed mid-fetch: {index}/{total} -> {page_index}/{page_total}")
        data.wire_bytes += resp.wire_bytes
        data.pages.append(FetchedPage(number, resp.gz_body, page_records))
    _validate(spec, data, extra_filter)
    return data


def _validate(spec: DatasetSpec, data: FetchedDataset, label: str) -> None:
    if data.landed_rows != data.expected_rows:
        raise SourceError(f"{spec.name} {label}: fetched {data.landed_rows} rows, source says {data.expected_rows}")
    # Every record carries a unique ID; fewer distinct IDs than rows means paging was not stable.
    ids = [rec["ID"] for page in data.pages for rec in page.records if "ID" in rec]
    data.distinct_ids = len(set(ids))
    if len(ids) != data.landed_rows or data.distinct_ids != data.landed_rows:
        raise SourceError(f"{spec.name} {label}: distinct IDs {data.distinct_ids} != rows {data.landed_rows} (unstable paging)")
    if spec.uniform_keys:
        first_keys = set(data.pages[0].records[0])
        for page in data.pages:
            for rec in page.records:
                if set(rec) != first_keys:
                    log.warning("%s %s: key set differs from first record; using union", spec.name, label)
                    return


def fetch_count(
    client: JsonClient, spec: DatasetSpec, extra_filter: str = "", base_url: str = BASE_URL
) -> tuple[str, int]:
    """Return `(source_index, total)` from a single `limit=1` probe request."""
    resp = client.get_json(page_url(spec, 0, limit=1, extra_filter=extra_filter, base_url=base_url))
    payload = resp.payload
    if "errors" in payload or "meta" not in payload:
        raise SourceError(f"unexpected API response: {str(payload)[:300]}")
    return payload["meta"]["index"]["name"], int(payload["meta"]["total"])


def fetch_agg(client: JsonClient, base_url: str = BASE_URL) -> tuple[str, int, list[dict[str, Any]], Response]:
    """FDIC's own per-REPDTE aggregates. Returns (source_index, total_rows, rows, response)."""
    resp = client.get_json(agg_url(base_url))
    index, total, rows = _read_page(resp)
    if sum(int(r["count"]) for r in rows) != total:
        raise SourceError("aggregate counts do not add up to meta.total (agg_limit too small?)")
    return index, total, rows, resp
