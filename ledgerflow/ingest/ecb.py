"""ECB daily euro foreign exchange reference rates (SDMX CSV dataonly) ingestion."""

import re
from datetime import date

from ledgerflow.ingest.csvsrc import parse_csv_records
from ledgerflow.ingest.fdic import FetchedDataset, FetchedPage, SourceError
from ledgerflow.ingest.http import JsonClient

DATASET_NAME = "fx_daily"
TABLE_NAME = "bronze.ecb_fx_daily"
BASE_URL = "https://data-api.ecb.europa.eu/service/data"
SERIES_PATH = "EXR/D..EUR.SP00.A"
REQUIRED_COLUMNS = frozenset(
    {
        "key",
        "freq",
        "currency",
        "currency_denom",
        "exr_type",
        "exr_suffix",
        "time_period",
        "obs_value",
    }
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def fx_daily_url(base_url: str = BASE_URL) -> str:
    return f"{base_url}/{SERIES_PATH}?format=csvdata&detail=dataonly"


def _validate_iso_date(raw: str) -> None:
    if not _ISO_DATE_RE.match(raw):
        raise SourceError(f"ecb fx_daily: invalid ISO time_period {raw!r}")
    try:
        date.fromisoformat(raw)
    except ValueError as exc:
        raise SourceError(f"ecb fx_daily: invalid ISO time_period {raw!r}") from exc


def parse_fx_daily(csv_text: str, *, gz_body: bytes = b"", wire_bytes: int = 0) -> FetchedDataset:
    """Parse ECB EXR `format=csvdata&detail=dataonly` CSV and verify `(key, time_period)` uniqueness."""
    columns, records = parse_csv_records(csv_text)
    missing = REQUIRED_COLUMNS - set(columns)
    if missing:
        raise SourceError(f"ecb fx_daily: missing columns {sorted(missing)} in {columns}")
    if not records:
        raise SourceError("ecb fx_daily: source reports 0 rows")
    seen_pairs: set[tuple[str, str]] = set()
    max_date = ""
    for rec in records:
        key = rec.get("key", "").strip()
        currency = rec.get("currency", "").strip()
        time_period = rec.get("time_period", "").strip()
        if not key or not currency or not time_period:
            raise SourceError(f"ecb fx_daily: blank key/currency/time_period in {rec!r}")
        _validate_iso_date(time_period)
        if time_period > max_date:
            max_date = time_period
        seen_pairs.add((key, time_period))
    distinct_pairs = len(seen_pairs)
    if distinct_pairs != len(records):
        raise SourceError(
            f"ecb fx_daily: duplicate (key, time_period) ({distinct_pairs} distinct of {len(records)})"
        )
    source_index = f"{SERIES_PATH}@max_time_period={max_date}"
    return FetchedDataset(
        source_index=source_index,
        expected_rows=len(records),
        pages=[FetchedPage(1, gz_body, records)],
        wire_bytes=wire_bytes,
        distinct_ids=distinct_pairs,
    )


def fetch_fx_daily(client: JsonClient, base_url: str = BASE_URL) -> FetchedDataset:
    resp = client.get_text(fx_daily_url(base_url=base_url))
    return parse_fx_daily(resp.payload, gz_body=resp.gz_body, wire_bytes=resp.wire_bytes)
