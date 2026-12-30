"""Trino warehouse SQL builders and client wrapper for Iceberg tables and views."""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol

from ledgerflow.ingest import load_env_file
from ledgerflow.ops.domains import (
    CATALOG,
    CRYPTO_MART_TABLE,
    KNOWN_MANIFEST_DATASETS,
    MANIFEST_TABLE,
    SCHEMA_BRONZE,
    SCHEMA_MARTS,
    SCHEMA_PUBLISHED,
    SCHEMA_STREAM,
    STREAM_BATCHES_TABLE,
    STREAM_QUARANTINE_TABLE,
    STREAM_TRADES_TABLE,
    GoldTable,
    check_ident,
)


@dataclass(frozen=True)
class TrinoSettings:
    host: str = "127.0.0.1"
    port: int = 8080
    user: str = "ledgerflow"
    catalog: str = CATALOG


def load_trino_settings(env_file: Path = Path(".env")) -> TrinoSettings:
    """Resolve Trino connection settings from `DBT_TRINO_*` env vars or `.env`."""
    file_values = load_env_file(env_file)

    def get(key: str, default: str) -> str:
        return os.environ.get(key) or file_values.get(key) or default

    return TrinoSettings(
        host=get("DBT_TRINO_HOST", "127.0.0.1"),
        port=int(get("DBT_TRINO_PORT", "8080")),
        user=get("DBT_TRINO_USER", "ledgerflow"),
        catalog=CATALOG,
    )


@dataclass(frozen=True)
class ManifestDatasetStat:
    dataset: str
    partitions: int
    expected_rows: int
    last_finished_at: datetime | None


def _check_snapshot_id(snapshot_id: int) -> int:
    if isinstance(snapshot_id, bool) or not isinstance(snapshot_id, int):
        raise ValueError(f"snapshot_id must be an integer, got {snapshot_id!r}")
    return snapshot_id


def create_published_schema_sql() -> str:
    return f"CREATE SCHEMA IF NOT EXISTS {CATALOG}.{SCHEMA_PUBLISHED}"


def current_snapshot_sql(schema: str, table: str) -> str:
    """Select the current `main` branch snapshot id from `$snapshots` joined to `$refs`."""
    s = check_ident(schema)
    t = check_ident(table)
    return (
        "SELECT s.snapshot_id "
        f'FROM {CATALOG}.{s}."{t}$snapshots" AS s '
        f'JOIN {CATALOG}.{s}."{t}$refs" AS r ON r.snapshot_id = s.snapshot_id '
        "WHERE r.name = 'main' "
        "ORDER BY s.committed_at DESC "
        "LIMIT 1"
    )


def snapshot_count_sql(schema: str, table: str, snapshot_id: int) -> str:
    s = check_ident(schema)
    t = check_ident(table)
    snap = _check_snapshot_id(snapshot_id)
    return f"SELECT count(*) FROM {CATALOG}.{s}.{t} FOR VERSION AS OF {snap}"


def published_view_sql(gold: GoldTable, snapshot_id: int) -> str:
    snap = _check_snapshot_id(snapshot_id)
    return (
        f"CREATE OR REPLACE VIEW {gold.published_view} AS "
        f"SELECT * FROM {gold.trino_table} FOR VERSION AS OF {snap}"
    )


def published_view_count_sql(gold: GoldTable) -> str:
    return f"SELECT count(*) FROM {gold.published_view}"


def table_count_sql(schema: str, table: str) -> str:
    s = check_ident(schema)
    t = check_ident(table)
    return f"SELECT count(*) FROM {CATALOG}.{s}.{t}"


def max_column_sql(schema: str, table: str, column: str) -> str:
    s = check_ident(schema)
    t = check_ident(table)
    c = check_ident(column)
    return f"SELECT max({c}) FROM {CATALOG}.{s}.{t}"


def manifest_totals_sql(datasets: Sequence[str]) -> str:
    if not datasets:
        raise ValueError("datasets must not be empty")
    validated: list[str] = []
    for ds in datasets:
        check_ident(ds)
        if ds not in KNOWN_MANIFEST_DATASETS:
            raise ValueError(f"unknown manifest dataset: {ds!r}")
        validated.append(f"'{ds}'")
    in_list = ", ".join(validated)
    return (
        "WITH latest AS ("
        "SELECT dataset, expected_rows, finished_at, "
        "row_number() OVER (PARTITION BY dataset, partition ORDER BY finished_at DESC) AS rn "
        f"FROM {CATALOG}.{SCHEMA_BRONZE}.{MANIFEST_TABLE} "
        f"WHERE status = 'ok' AND dataset IN ({in_list})"
        ") "
        "SELECT dataset, count(*) AS partitions, "
        "coalesce(sum(expected_rows), 0) AS expected_rows, "
        "max(finished_at) AS last_finished_at "
        "FROM latest WHERE rn = 1 GROUP BY dataset"
    )


def crypto_product_counts_sql() -> str:
    mart = f"{CATALOG}.{SCHEMA_MARTS}.{CRYPTO_MART_TABLE}"
    sink = f"{CATALOG}.{SCHEMA_STREAM}.{STREAM_TRADES_TABLE}"
    return (
        "WITH mart AS ("
        "SELECT product_id, count(*) AS mart_rows, max(ingested_at) AS max_ingested_at "
        f"FROM {mart} GROUP BY product_id"
        "), "
        "cutoff AS (SELECT max(max_ingested_at) AS cutoff_ts FROM mart), "
        "sink AS ("
        "SELECT product_id, count(*) AS sink_rows "
        f"FROM {sink} CROSS JOIN cutoff "
        "WHERE cutoff.cutoff_ts IS NULL "
        "OR cast(ingested_at AT TIME ZONE 'UTC' AS timestamp(6)) <= cutoff.cutoff_ts "
        "GROUP BY product_id"
        ") "
        "SELECT coalesce(s.product_id, m.product_id) AS product_id, "
        "coalesce(s.sink_rows, 0) AS sink_rows, "
        "coalesce(m.mart_rows, 0) AS mart_rows "
        "FROM sink AS s FULL OUTER JOIN mart AS m ON m.product_id = s.product_id "
        "ORDER BY 1"
    )


def crypto_quarantine_counts_sql() -> str:
    batches = f"{CATALOG}.{SCHEMA_STREAM}.{STREAM_BATCHES_TABLE}"
    quarantine = f"{CATALOG}.{SCHEMA_STREAM}.{STREAM_QUARANTINE_TABLE}"
    return (
        "SELECT "
        f"(SELECT coalesce(sum(rows_invalid), 0) FROM {batches}) AS invalid_rows, "
        f"(SELECT count(*) FROM {quarantine}) AS quarantine_rows"
    )


def optimize_table_sql(schema: str, table: str) -> str:
    s = check_ident(schema)
    t = check_ident(table)
    return f"ALTER TABLE {CATALOG}.{s}.{t} EXECUTE optimize"


def expire_snapshots_sql(schema: str, table: str, retention_days: int) -> str:
    s = check_ident(schema)
    t = check_ident(table)
    if isinstance(retention_days, bool) or not isinstance(retention_days, int) or retention_days < 1:
        raise ValueError(f"retention_days must be an integer >= 1, got {retention_days!r}")
    return (
        f"ALTER TABLE {CATALOG}.{s}.{t} "
        f"EXECUTE expire_snapshots(retention_threshold => '{retention_days}d')"
    )


def table_exists_sql(schema: str, table: str) -> str:
    s = check_ident(schema)
    t = check_ident(table)
    return (
        f"SELECT 1 FROM {CATALOG}.information_schema.tables "
        f"WHERE table_schema = '{s}' AND table_name = '{t}' LIMIT 1"
    )


class Warehouse(Protocol):
    """Interface for querying and managing Iceberg tables and published views in Trino."""

    def manifest_dataset_stats(self, datasets: Sequence[str]) -> dict[str, ManifestDatasetStat]: ...

    def table_count(self, schema: str, table: str) -> int: ...

    def max_value(self, schema: str, table: str, column: str) -> Any: ...

    def crypto_product_counts(self) -> list[tuple[str, int, int]]: ...

    def crypto_invalid_counts(self) -> tuple[int, int]: ...

    def current_snapshot_id(self, schema: str, table: str) -> int | None: ...

    def snapshot_row_count(self, schema: str, table: str, snapshot_id: int) -> int: ...

    def ensure_published_schema(self) -> None: ...

    def create_published_view(self, gold: GoldTable, snapshot_id: int) -> None: ...

    def published_view_row_count(self, gold: GoldTable) -> int: ...

    def table_exists(self, schema: str, table: str) -> bool: ...

    def optimize_table(self, schema: str, table: str) -> None: ...

    def expire_snapshots(self, schema: str, table: str, retention_days: int) -> None: ...


class TrinoWarehouse:
    """Trino implementation of `Warehouse` using `trino.dbapi` (lazily connected)."""

    def __init__(self, settings: TrinoSettings, *, connect_fn: Any = None) -> None:
        self._settings = settings
        self._connect_fn = connect_fn
        self._conn: Any = None

    @classmethod
    def from_env(cls, env_file: Path = Path(".env")) -> TrinoWarehouse:
        return cls(load_trino_settings(env_file))

    def _connection(self) -> Any:
        if self._conn is None:
            if self._connect_fn is not None:
                self._conn = self._connect_fn(self._settings)
            else:
                import trino

                self._conn = trino.dbapi.connect(
                    host=self._settings.host,
                    port=self._settings.port,
                    user=self._settings.user,
                    catalog=self._settings.catalog,
                )
        return self._conn

    def _query_all(self, sql: str) -> list[tuple[Any, ...]]:
        cur = self._connection().cursor()
        cur.execute(sql)
        rows = cur.fetchall()
        return [tuple(r) for r in rows] if rows else []

    def _query_one(self, sql: str) -> tuple[Any, ...] | None:
        rows = self._query_all(sql)
        return rows[0] if rows else None

    def _execute(self, sql: str) -> None:
        cur = self._connection().cursor()
        cur.execute(sql)
        if getattr(cur, "description", None):
            cur.fetchall()

    def manifest_dataset_stats(self, datasets: Sequence[str]) -> dict[str, ManifestDatasetStat]:
        rows = self._query_all(manifest_totals_sql(datasets))
        return {
            str(r[0]): ManifestDatasetStat(
                dataset=str(r[0]),
                partitions=int(r[1]),
                expected_rows=int(r[2]),
                last_finished_at=r[3],
            )
            for r in rows
        }

    def table_count(self, schema: str, table: str) -> int:
        row = self._query_one(table_count_sql(schema, table))
        return int(row[0]) if row and row[0] is not None else 0

    def max_value(self, schema: str, table: str, column: str) -> Any:
        row = self._query_one(max_column_sql(schema, table, column))
        return row[0] if row else None

    def crypto_product_counts(self) -> list[tuple[str, int, int]]:
        rows = self._query_all(crypto_product_counts_sql())
        return [(str(r[0]), int(r[1]), int(r[2])) for r in rows]

    def crypto_invalid_counts(self) -> tuple[int, int]:
        row = self._query_one(crypto_quarantine_counts_sql())
        if row is None:
            return (0, 0)
        return (int(row[0]), int(row[1]))

    def current_snapshot_id(self, schema: str, table: str) -> int | None:
        row = self._query_one(current_snapshot_sql(schema, table))
        return int(row[0]) if row and row[0] is not None else None

    def snapshot_row_count(self, schema: str, table: str, snapshot_id: int) -> int:
        row = self._query_one(snapshot_count_sql(schema, table, snapshot_id))
        return int(row[0]) if row and row[0] is not None else 0

    def ensure_published_schema(self) -> None:
        self._execute(create_published_schema_sql())

    def create_published_view(self, gold: GoldTable, snapshot_id: int) -> None:
        self._execute(published_view_sql(gold, snapshot_id))

    def published_view_row_count(self, gold: GoldTable) -> int:
        row = self._query_one(published_view_count_sql(gold))
        return int(row[0]) if row and row[0] is not None else 0

    def table_exists(self, schema: str, table: str) -> bool:
        if self._query_one(table_exists_sql(schema, table)) is not None:
            return True
        # With the catalog down, information_schema returns no rows instead of an error. Listing the schemas
        # does raise, so an outage is never reported as a missing table.
        self._query_all(f"SHOW SCHEMAS FROM {CATALOG}")
        return False

    def optimize_table(self, schema: str, table: str) -> None:
        self._execute(optimize_table_sql(schema, table))

    def expire_snapshots(self, schema: str, table: str, retention_days: int) -> None:
        self._execute(expire_snapshots_sql(schema, table, retention_days))
