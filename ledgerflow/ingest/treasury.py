"""US Treasury Fiscal Data API (JSON) and par yield curve (CSV) ingestion."""

import logging
import math
import re
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import urlencode

from ledgerflow.ingest.csvsrc import parse_csv_records
from ledgerflow.ingest.fdic import FetchedDataset, FetchedPage, SourceError
from ledgerflow.ingest.http import JsonClient, Response

log = logging.getLogger("ledgerflow.ingest")

FISCAL_BASE_URL = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"
YIELD_CURVE_BASE_URL = "https://home.treasury.gov"
PAGE_SIZE = 10_000

KNOWN_YIELD_COLUMNS: tuple[str, ...] = (
    "date",
    "t_1_mo",
    "t_1_5_month",
    "t_2_mo",
    "t_3_mo",
    "t_4_mo",
    "t_6_mo",
    "t_1_yr",
    "t_2_yr",
    "t_3_yr",
    "t_5_yr",
    "t_7_yr",
    "t_10_yr",
    "t_20_yr",
    "t_30_yr",
)

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_US_DATE_RE = re.compile(r"^\d{1,2}/\d{1,2}/\d{4}$")


@dataclass(frozen=True)
class TreasurySpec:
    name: str
    kind: str  # "fiscal" (JSON API) or "yield_curve" (CSV per year)
    first_year: int
    endpoint: str = ""
    sort: str = "record_date,src_line_nbr"

    @property
    def table(self) -> str:
        return f"bronze.treasury_{self.name}"

    @property
    def ext(self) -> str:
        return "csv" if self.kind == "yield_curve" else "json"


SPECS: dict[str, TreasurySpec] = {
    "dts_operating_cash": TreasurySpec(
        "dts_operating_cash", "fiscal", 2005, "v1/accounting/dts/operating_cash_balance"
    ),
    "dts_deposits_withdrawals": TreasurySpec(
        "dts_deposits_withdrawals", "fiscal", 2005, "v1/accounting/dts/deposits_withdrawals_operating_cash"
    ),
    "dts_debt_subject_to_limit": TreasurySpec(
        "dts_debt_subject_to_limit", "fiscal", 2005, "v1/accounting/dts/debt_subject_to_limit"
    ),
    "debt_to_penny": TreasurySpec("debt_to_penny", "fiscal", 1993, "v2/accounting/od/debt_to_penny"),
    "yield_curve": TreasurySpec("yield_curve", "yield_curve", 1990),
}
ALL_DATASETS = list(SPECS)


@dataclass
class YieldFetchedDataset(FetchedDataset):
    """Wide yield-curve dataset whose schema always carries known tenors plus any new CSV columns."""

    extra_keys: tuple[str, ...] = KNOWN_YIELD_COLUMNS

    def union_keys(self) -> list[str]:
        return sorted(set(super().union_keys()) | set(self.extra_keys))


def years_for_spec(spec: TreasurySpec, year_from: int, year_to: int) -> list[int]:
    start = max(year_from, spec.first_year)
    return list(range(start, year_to + 1)) if start <= year_to else []


def year_filter(year: int) -> str:
    return f"record_date:gte:{year:04d}-01-01,record_date:lte:{year:04d}-12-31"


def page_numbers(total: int, page_size: int = PAGE_SIZE) -> list[int]:
    """1-based page numbers needed to read `total` rows."""
    if total < 0:
        raise ValueError("total must be >= 0")
    return list(range(1, math.ceil(total / page_size) + 1))


def fiscal_page_url(
    spec: TreasurySpec,
    year: int,
    page_number: int = 1,
    page_size: int = PAGE_SIZE,
    base_url: str = FISCAL_BASE_URL,
) -> str:
    if page_number < 1:
        raise ValueError("page_number must be >= 1")
    params = {
        "filter": year_filter(year),
        "sort": spec.sort,
        "page[number]": page_number,
        "page[size]": page_size,
    }
    return f"{base_url}/{spec.endpoint}?{urlencode(params, safe=':,')}"


def fiscal_probe_url(spec: TreasurySpec, year: int, base_url: str = FISCAL_BASE_URL) -> str:
    params = {
        "filter": year_filter(year),
        "fields": "record_date",
        "sort": "-record_date",
        "page[number]": 1,
        "page[size]": 1,
    }
    return f"{base_url}/{spec.endpoint}?{urlencode(params, safe=':,')}"


def yield_curve_url(year: int, base_url: str = YIELD_CURVE_BASE_URL) -> str:
    return (
        f"{base_url}/resource-center/data-chart-center/interest-rates/"
        f"daily-treasury-rates.csv/{year:04d}/all"
        f"?type=daily_treasury_yield_curve&field_tdr_date_value={year:04d}&page&_format=csv"
    )


def fiscal_source_index(spec: TreasurySpec, year: int, max_record_date: str) -> str:
    return f"{spec.endpoint}?year={year:04d}@max_record_date={max_record_date}"


def _cell_text(value: Any) -> str | None:
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _parse_iso_date(raw: Any, label: str) -> date:
    if not isinstance(raw, str) or not _ISO_DATE_RE.match(raw):
        raise SourceError(f"{label}: invalid ISO record_date {raw!r}")
    try:
        return date.fromisoformat(raw)
    except ValueError as exc:
        raise SourceError(f"{label}: invalid ISO record_date {raw!r}") from exc


def _parse_us_date(raw: Any, label: str) -> date:
    if not isinstance(raw, str) or not _US_DATE_RE.match(raw):
        raise SourceError(f"{label}: invalid MM/DD/YYYY date {raw!r}")
    try:
        return datetime.strptime(raw, "%m/%d/%Y").date()
    except ValueError as exc:
        raise SourceError(f"{label}: invalid MM/DD/YYYY date {raw!r}") from exc


def _read_fiscal_page(resp: Response) -> tuple[int, list[dict[str, Any]]]:
    payload = resp.payload
    if (
        not isinstance(payload, dict)
        or "error" in payload
        or "errors" in payload
        or "meta" not in payload
        or "data" not in payload
        or "total-count" not in payload["meta"]
    ):
        raise SourceError(f"unexpected Fiscal Data response: {str(payload)[:300]}")
    records = payload["data"]
    if not isinstance(records, list):
        raise SourceError("Fiscal Data payload['data'] is not a list")
    return int(payload["meta"]["total-count"]), records


def probe_fiscal_year(
    client: JsonClient, spec: TreasurySpec, year: int, base_url: str = FISCAL_BASE_URL
) -> tuple[str, int]:
    """Read `(source_index, expected_rows)` with a 1-row descending probe for historical resume checks."""
    resp = client.get_json(fiscal_probe_url(spec, year, base_url=base_url))
    total, records = _read_fiscal_page(resp)
    if total == 0 or not records:
        raise SourceError(f"{spec.name} year={year}: source reports 0 rows")
    max_raw = records[0].get("record_date")
    parsed = _parse_iso_date(max_raw, f"{spec.name} year={year}")
    if parsed.year != year:
        raise SourceError(f"{spec.name} year={year}: record_date {max_raw!r} outside year {year}")
    assert isinstance(max_raw, str)
    return fiscal_source_index(spec, year, max_raw), total


def fetch_fiscal_year(
    client: JsonClient,
    spec: TreasurySpec,
    year: int,
    *,
    page_size: int = PAGE_SIZE,
    base_url: str = FISCAL_BASE_URL,
    attempts: int = 2,
) -> FetchedDataset:
    """Fetch every page of one Fiscal Data calendar-year partition; refetches once on mid-fetch drift."""
    last: SourceError | None = None
    for _ in range(attempts):
        try:
            return _fetch_fiscal_once(client, spec, year, page_size=page_size, base_url=base_url)
        except SourceError as exc:
            last = exc
            log.warning("%s year=%d: %s; refetching", spec.name, year, exc)
    raise last or SourceError("fetch failed")


def _fetch_fiscal_once(
    client: JsonClient, spec: TreasurySpec, year: int, *, page_size: int, base_url: str
) -> FetchedDataset:
    first = client.get_json(fiscal_page_url(spec, year, 1, page_size=page_size, base_url=base_url))
    total, records = _read_fiscal_page(first)
    if total == 0:
        raise SourceError(f"{spec.name} year={year}: source reports 0 rows")
    pages = [FetchedPage(1, first.gz_body, records)]
    wire_bytes = first.wire_bytes
    for number in page_numbers(total, page_size=page_size)[1:]:
        resp = client.get_json(fiscal_page_url(spec, year, number, page_size=page_size, base_url=base_url))
        page_total, page_records = _read_fiscal_page(resp)
        if page_total != total:
            raise SourceError(f"{spec.name} year={year}: total-count changed mid-fetch: {total} -> {page_total}")
        wire_bytes += resp.wire_bytes
        pages.append(FetchedPage(number, resp.gz_body, page_records))
    max_date, distinct_rows = _validate_fiscal(spec, year, pages, total)
    return FetchedDataset(
        source_index=fiscal_source_index(spec, year, max_date),
        expected_rows=total,
        pages=pages,
        wire_bytes=wire_bytes,
        distinct_ids=distinct_rows,
    )


def _validate_fiscal(
    spec: TreasurySpec, year: int, pages: list[FetchedPage], expected_rows: int
) -> tuple[str, int]:
    landed = sum(len(p.records) for p in pages)
    if landed != expected_rows:
        raise SourceError(
            f"{spec.name} year={year}: fetched {landed} rows, meta total-count is {expected_rows}"
        )
    label = f"{spec.name} year={year}"
    seen_rows: set[tuple[tuple[str, str | None], ...]] = set()
    max_date = ""
    for page in pages:
        for rec in page.records:
            raw_date = rec.get("record_date")
            parsed = _parse_iso_date(raw_date, label)
            if parsed.year != year:
                raise SourceError(f"{label}: record_date {raw_date!r} outside year {year}")
            assert isinstance(raw_date, str)
            if raw_date > max_date:
                max_date = raw_date
            seen_rows.add(tuple(sorted((k, _cell_text(v)) for k, v in rec.items())))
    distinct_rows = len(seen_rows)
    if distinct_rows != landed:
        raise SourceError(f"{label}: distinct rows {distinct_rows} != rows {landed}")
    return max_date, distinct_rows


def parse_yield_curve_year(
    csv_text: str, year: int, *, gz_body: bytes = b"", wire_bytes: int = 0
) -> YieldFetchedDataset:
    """Parse and validate one calendar year of the Treasury par yield curve CSV."""
    label = f"yield_curve year={year}"
    columns, records = parse_csv_records(csv_text, digit_prefix="t_")
    if "date" not in columns or len(columns) < 2:
        raise SourceError(f"{label}: missing Date or tenor columns in {columns}")
    if not records:
        raise SourceError(f"{label}: source reports 0 rows")
    parsed_dates: list[date] = []
    for rec in records:
        raw_date = rec.get("date", "").strip()
        parsed = _parse_us_date(raw_date, label)
        if parsed.year != year:
            raise SourceError(f"{label}: date {raw_date!r} outside year {year}")
        parsed_dates.append(parsed)
    distinct_dates = len(set(parsed_dates))
    if distinct_dates != len(records):
        raise SourceError(f"{label}: duplicate dates ({distinct_dates} distinct of {len(records)})")
    source_index = f"daily_treasury_yield_curve?year={year:04d}@max_date={max(parsed_dates).isoformat()}"
    return YieldFetchedDataset(
        source_index=source_index,
        expected_rows=len(records),
        pages=[FetchedPage(1, gz_body, records)],
        wire_bytes=wire_bytes,
        distinct_ids=distinct_dates,
    )


def fetch_yield_curve_year(
    client: JsonClient, year: int, base_url: str = YIELD_CURVE_BASE_URL
) -> YieldFetchedDataset:
    resp = client.get_text(yield_curve_url(year, base_url=base_url))
    return parse_yield_curve_year(resp.payload, year, gz_body=resp.gz_body, wire_bytes=resp.wire_bytes)
