"""Bronze Iceberg tables written with PyIceberg. Every source field is a lower-cased string column."""

import functools
import threading
import time
import warnings
from datetime import datetime, timezone
from typing import Any

import pyarrow as pa
from pyiceberg.catalog import Catalog, load_catalog
from pyiceberg.exceptions import (
    CommitFailedException,
    NamespaceAlreadyExistsError,
    NoSuchTableError,
    RESTError,
)
from pyiceberg.expressions import EqualTo

from ledgerflow.ingest import Settings

NAMESPACE = "bronze"
MANIFEST_TABLE = f"{NAMESPACE}.ingest_manifest"

META_FIELDS = [
    pa.field("_run_id", pa.string()),
    pa.field("_ingested_at", pa.timestamp("us", tz="UTC")),
    pa.field("_source_index", pa.string()),
    pa.field("_page", pa.int32()),
    pa.field("_row_in_page", pa.int32()),
]
MANIFEST_SCHEMA = pa.schema(
    [
        pa.field("run_id", pa.string()),
        pa.field("dataset", pa.string()),
        pa.field("partition", pa.string()),
        pa.field("source_index", pa.string()),
        pa.field("expected_rows", pa.int64()),
        pa.field("landed_rows", pa.int64()),
        pa.field("bronze_rows", pa.int64()),
        pa.field("pages", pa.int32()),
        pa.field("started_at", pa.timestamp("us", tz="UTC")),
        pa.field("finished_at", pa.timestamp("us", tz="UTC")),
        pa.field("status", pa.string()),
    ]
)


def lexical(value: Any) -> str | None:
    """Source value -> bronze string. Numbers already arrive as their source text."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def bronze_schema(keys: list[str], *, partitioned: bool = False) -> pa.Schema:
    """Sorted lower-case string columns followed by the metadata columns."""
    columns = sorted({k.lower() for k in keys})
    meta = [pa.field("_partition", pa.string())] + META_FIELDS if partitioned else META_FIELDS
    return pa.schema([pa.field(c, pa.string()) for c in columns] + meta)


def to_arrow(
    pages: list[tuple[int, list[dict[str, Any]]]],
    keys: list[str],
    run_id: str,
    source_index: str,
    ingested_at: datetime,
    renames: dict[str, str] | None = None,
    *,
    partition: str | None = None,
) -> pa.Table:
    """Build one arrow table from (page_number, records) pairs. Missing keys become NULL."""
    renames = renames or {}
    schema = bronze_schema([renames.get(k, k) for k in keys], partitioned=partition is not None)
    source_by_column = {renames.get(k, k).lower(): k for k in keys}
    flat: list[tuple[int, int, dict[str, Any]]] = [
        (number, i, rec) for number, records in pages for i, rec in enumerate(records)
    ]
    arrays: list[pa.Array] = []
    for column_field in schema:
        name = column_field.name
        if name in source_by_column:
            src = source_by_column[name]
            arrays.append(pa.array([lexical(rec.get(src)) for _, _, rec in flat], type=pa.string()))
        elif name == "_partition":
            arrays.append(pa.array([partition] * len(flat), type=pa.string()))
        elif name == "_run_id":
            arrays.append(pa.array([run_id] * len(flat), type=pa.string()))
        elif name == "_ingested_at":
            arrays.append(pa.array([ingested_at] * len(flat), type=column_field.type))
        elif name == "_source_index":
            arrays.append(pa.array([source_index] * len(flat), type=pa.string()))
        elif name == "_page":
            arrays.append(pa.array([n for n, _, _ in flat], type=pa.int32()))
        else:  # _row_in_page
            arrays.append(pa.array([i for _, i, _ in flat], type=pa.int32()))
    return pa.Table.from_arrays(arrays, schema=schema)


def columns_to_arrow(
    columns: dict[str, list[str | None]],
    pages: list[int],
    rows_in_page: list[int],
    run_id: str,
    source_index: str,
    ingested_at: datetime,
    *,
    partition: str | None = None,
) -> pa.Table:
    """Build a bronze arrow table directly from pre-extracted string columns (bounded-memory path)."""
    num_rows = len(pages)
    if len(rows_in_page) != num_rows or any(len(vals) != num_rows for vals in columns.values()):
        raise ValueError("all columns, pages, and rows_in_page must have the same length")
    schema = bronze_schema(list(columns), partitioned=partition is not None)
    by_lower = {k.lower(): vals for k, vals in columns.items()}
    arrays: list[pa.Array] = []
    for column_field in schema:
        name = column_field.name
        if name in by_lower:
            arrays.append(pa.array(by_lower[name], type=pa.string()))
        elif name == "_partition":
            arrays.append(pa.array([partition] * num_rows, type=pa.string()))
        elif name == "_run_id":
            arrays.append(pa.array([run_id] * num_rows, type=pa.string()))
        elif name == "_ingested_at":
            arrays.append(pa.array([ingested_at] * num_rows, type=column_field.type))
        elif name == "_source_index":
            arrays.append(pa.array([source_index] * num_rows, type=pa.string()))
        elif name == "_page":
            arrays.append(pa.array(pages, type=pa.int32()))
        else:  # _row_in_page
            arrays.append(pa.array(rows_in_page, type=pa.int32()))
    return pa.Table.from_arrays(arrays, schema=schema)


def connect(settings: Settings) -> Catalog:
    return load_catalog(
        "rest",
        **{
            "type": "rest",
            "uri": settings.iceberg_rest_uri,
            "s3.endpoint": settings.s3_endpoint,
            "s3.access-key-id": settings.s3_access_key,
            "s3.secret-access-key": settings.s3_secret_key,
            "s3.region": settings.s3_region,
            "s3.path-style-access": "true",
        },
    )


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def retried(method):
    """Retry a Bronze operation on transient catalog-side failures (the REST catalog sits on SQLite).

    Every wrapped operation is safe to repeat: overwrites are idempotent and a duplicated manifest row is
    harmless because readers take the latest row per partition.
    """

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        attempts = 5
        for attempt in range(attempts):
            try:
                return method(self, *args, **kwargs)
            except (RESTError, CommitFailedException) as exc:
                if attempt == attempts - 1:
                    raise
                print(f"catalog error, retrying ({attempt + 1}/{attempts - 1}): {type(exc).__name__}")
                time.sleep(2.0 * 2**attempt)

    return wrapper


class Bronze:
    """All Iceberg commits go through one lock, so worker threads never race on a table."""

    def __init__(self, catalog: Catalog):
        self._catalog = catalog
        self._lock = threading.Lock()
        try:
            catalog.create_namespace(NAMESPACE)
        except NamespaceAlreadyExistsError:
            pass

    def _table(self, name: str, schema: pa.Schema, partition_column: str | None = None):
        try:
            table = self._catalog.load_table(name)
        except NoSuchTableError:
            table = self._catalog.create_table(name, schema=schema)
            if partition_column:
                with table.update_spec() as spec:
                    spec.add_identity(partition_column)
            return table
        with table.update_schema() as update:  # additive only: new source columns never drop old ones
            update.union_by_name(schema)
        return self._catalog.load_table(name)

    @staticmethod
    def _align(table, data: pa.Table) -> pa.Table:
        """Reorder to the table schema, filling columns this write does not carry with NULL."""
        target = table.schema().as_arrow()
        columns = [
            data[f.name].cast(f.type) if f.name in data.column_names else pa.nulls(data.num_rows, f.type)
            for f in target
        ]
        return pa.Table.from_arrays(columns, schema=target)

    @retried
    def replace_partition(self, name: str, data: pa.Table, column: str, value: str) -> int:
        """Atomically replace one identity partition; returns the row count read back afterwards."""
        with self._lock:
            table = self._table(name, data.schema, partition_column=column)
            with warnings.catch_warnings():  # first load of a partition: the delete matches nothing
                warnings.filterwarnings("ignore", message="Delete operation did not match any records")
                table.overwrite(self._align(table, data), overwrite_filter=EqualTo(column, value))
            return self._count(name, EqualTo(column, value), column)

    @retried
    def replace_all(self, name: str, data: pa.Table) -> int:
        with self._lock:
            table = self._table(name, data.schema)
            with warnings.catch_warnings():
                warnings.filterwarnings("ignore", message="Delete operation did not match any records")
                table.overwrite(self._align(table, data))
            return self._count(name, None, data.column_names[0])

    def _count(self, name: str, row_filter, column: str) -> int:
        table = self._catalog.load_table(name)
        scan = table.scan(row_filter=row_filter, selected_fields=(column,)) if row_filter is not None else (
            table.scan(selected_fields=(column,))
        )
        return scan.to_arrow().num_rows

    @retried
    def append_manifest(self, row: dict[str, Any]) -> None:
        with self._lock:
            table = self._table(MANIFEST_TABLE, MANIFEST_SCHEMA)
            table.append(pa.Table.from_pylist([row], schema=MANIFEST_SCHEMA))

    @retried
    def manifest_rows(self) -> list[dict[str, Any]]:
        with self._lock:
            try:
                table = self._catalog.load_table(MANIFEST_TABLE)
            except NoSuchTableError:
                return []
            return table.scan().to_arrow().to_pylist()


def latest_ok_manifests(rows: list[dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    """Latest successful manifest row per (dataset, partition)."""
    latest: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if row["status"] != "ok":
            continue
        key = (row["dataset"], row["partition"])
        if key not in latest or row["finished_at"] > latest[key]["finished_at"]:
            latest[key] = row
    return latest


def should_skip(
    latest_ok: dict[str, Any] | None, source_index: str, expected_rows: int, force: bool = False
) -> bool:
    """Resume rule: skip when the last good load saw the same snapshot and the same row count."""
    if force or latest_ok is None:
        return False
    return latest_ok["source_index"] == source_index and latest_ok["expected_rows"] == expected_rows


def should_skip_snapshot(
    latest_ok: dict[str, Any] | None, source_index: str, *, force: bool = False
) -> bool:
    """Content-addressed resume rule: skip when the last good load came from the same sha256 snapshot."""
    if force or latest_ok is None:
        return False
    return latest_ok["source_index"] == source_index


def should_skip_year(
    latest_ok: dict[str, Any] | None,
    source_index: str,
    expected_rows: int,
    *,
    year: int,
    current_year: int,
    force: bool = False,
) -> bool:
    """Year-partition resume rule: the current year (and any future year) is always refreshed."""
    if year >= current_year:
        return False
    return should_skip(latest_ok, source_index, expected_rows, force=force)
