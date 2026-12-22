"""CSV parsing and safe lower-case header normalisation for tabular public sources."""

import csv
import io
import re

from ledgerflow.ingest.fdic import SourceError

_NON_ALNUM_RE = re.compile(r"[^a-z0-9]+")


def normalize_header(header: str, *, digit_prefix: str = "t_") -> str:
    """Turn a CSV header into a lower-case SQL/Iceberg identifier (`"1.5 Month"` -> `"t_1_5_month"`)."""
    cleaned = header.lstrip("\ufeff").strip().lower()
    ident = _NON_ALNUM_RE.sub("_", cleaned).strip("_")
    if not ident:
        raise SourceError(f"CSV header {header!r} normalises to an empty identifier")
    if ident[0].isdigit():
        ident = f"{digit_prefix}{ident}"
    return ident


def normalize_headers(headers: list[str], *, digit_prefix: str = "t_") -> list[str]:
    if not headers:
        raise SourceError("CSV header row is empty")
    columns: list[str] = []
    seen: set[str] = set()
    for raw in headers:
        col = normalize_header(raw, digit_prefix=digit_prefix)
        if col in seen:
            raise SourceError(f"duplicate CSV column after normalisation: {col!r} (from {raw!r})")
        seen.add(col)
        columns.append(col)
    return columns


def parse_csv_records(text: str, *, digit_prefix: str = "t_") -> tuple[list[str], list[dict[str, str]]]:
    """Parse CSV text into `(normalised_columns, row_dicts)` keeping exact cell text."""
    reader = csv.reader(io.StringIO(text, newline=""))
    raw_headers: list[str] | None = None
    header_line = 0
    for line_no, row in enumerate(reader, start=1):
        if row and any(cell.strip() for cell in row):
            raw_headers = row
            header_line = line_no
            break
    if raw_headers is None:
        raise SourceError("empty CSV response")
    columns = normalize_headers(raw_headers, digit_prefix=digit_prefix)
    records: list[dict[str, str]] = []
    for offset, row in enumerate(reader, start=1):
        if not row or all(cell == "" for cell in row):
            continue
        if len(row) != len(columns):
            raise SourceError(
                f"CSV line {header_line + offset}: expected {len(columns)} columns, got {len(row)}"
            )
        records.append(dict(zip(columns, row)))
    return columns, records
