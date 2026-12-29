"""Blue/green rebuild: load the idle colour from published snapshots, verify it, then switch views."""

from __future__ import annotations

import os
import time
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ledgerflow.ingest import load_env_file
from ledgerflow.serving import schema, verify
from ledgerflow.serving.client import ClickHouseClient, ClickHouseError
from ledgerflow.serving.compare import CheckResult, idle_colour, parse_live_colour
from ledgerflow.serving.store import ServingStore
from ledgerflow.serving.trino import QueryFn, snapshot_table

# Slices of cik hash for the collapsing insert, so its window holds one slice at a time.
METRIC_YEAR_SLICES = 16

LOAD_SETTINGS = {
    "max_memory_usage": 900_000_000,
    "max_threads": 2,
    "max_insert_threads": 1,
    "max_bytes_before_external_group_by": 300_000_000,
    "max_bytes_before_external_sort": 300_000_000,
    # A NULL in a column declared not nullable must fail the load, not turn into a default value.
    "insert_null_as_default": 0,
}

# (statement name, source gold table or None when loaded from a table of the same colour)
LOAD_PLAN: tuple[tuple[str, str | None], ...] = (
    ("trades", verify.TRADES),
    ("sec_facts", verify.FACTS),
    ("sec_facts_latest", None),
    ("sec_metric_year", None),
    ("company_annual", verify.COMPANY_ANNUAL),
    ("company_dim", verify.COMPANIES),
    ("institution_dim", verify.INSTITUTIONS),
)
# Tables that must hold exactly the published row count of their source.
FULL_COPIES = frozenset({"trades", "sec_facts", "company_annual", "company_dim"})


@dataclass(frozen=True)
class LakeSettings:
    """How ClickHouse (inside the compose network) reaches Iceberg REST and the object store."""

    catalog_url: str
    storage_endpoint: str
    warehouse: str
    access_key: str = field(repr=False)
    secret_key: str = field(repr=False)


def load_lake_settings(env_file: Path = Path(".env")) -> LakeSettings:
    """Resolve Iceberg catalog and S3 settings seen from inside the ClickHouse container."""
    file_values = load_env_file(env_file)

    def get(key: str, default: str) -> str:
        return os.environ.get(key) or file_values.get(key) or default

    bucket = get("S3_BUCKET", "lakehouse")
    return LakeSettings(
        catalog_url=get("CLICKHOUSE_ICEBERG_URL", "http://iceberg-rest:8181/v1"),
        storage_endpoint=get("CLICKHOUSE_S3_ENDPOINT", f"http://objectstore:8333/{bucket}"),
        warehouse=f"s3://{bucket}/",
        access_key=get("S3_ACCESS_KEY", "ledgerflow"),
        secret_key=get("S3_SECRET_KEY", "ledgerflow-dev-secret"),
    )


def create_lake_sql(lake: LakeSettings) -> str:
    """DDL of the catalog database. Contains credentials: send with secret=True, never print."""
    q = schema.sql_string
    return (
        f"CREATE DATABASE lake ENGINE = DataLakeCatalog({q(lake.catalog_url)}, {q(lake.access_key)}, "
        f"{q(lake.secret_key)}) SETTINGS catalog_type = 'rest', warehouse = {q(lake.warehouse)}, "
        f"storage_endpoint = {q(lake.storage_endpoint)}"
    )


def live_colour(client: ClickHouseClient) -> str | None:
    """The colour the `serving.trades` view reads now."""
    rows = client.query(
        "SELECT as_select FROM system.tables WHERE database = 'serving' AND name = 'trades'"
    )
    return parse_live_colour(rows[0][0] if rows else None)


def switch_views(client: ClickHouseClient, colour: str) -> None:
    """Point every view in `serving` at `colour`."""
    client.execute("CREATE DATABASE IF NOT EXISTS serving")
    for sql in schema.load_statements(schema.VIEWS_FILE).values():
        client.execute(schema.render(sql, db=colour))


def create_colour(client: ClickHouseClient, colour: str) -> None:
    """Drop and recreate a colour database with empty tables and dictionaries."""
    client.execute(f"DROP DATABASE IF EXISTS {schema.check_colour(colour)} SYNC")
    client.execute(f"CREATE DATABASE {colour}")
    for sql in schema.load_statements(schema.TABLES_FILE).values():
        client.execute(schema.render(sql, db=colour))
    user = schema.sql_string(client.settings.user)
    password = schema.sql_string(client.settings.password)
    for sql in schema.load_statements(schema.DICTIONARIES_FILE).values():
        client.execute(schema.render(sql, db=colour, user=user, password=password), secret=True)


def load_colour(
    client: ClickHouseClient,
    colour: str,
    snapshots: Mapping[str, int],
    row_counts: Mapping[str, int],
    log: Callable[[str], None],
) -> dict[str, dict[str, Any]]:
    """Load every table once; return snapshot, rows and seconds per table."""
    statements = schema.load_statements(schema.LOAD_FILE)
    loaded: dict[str, dict[str, Any]] = {}
    for table, source in LOAD_PLAN:
        started = time.monotonic()
        values: dict[str, str | int] = {}
        if source is not None:
            values["snapshot"] = int(snapshots[source])
        if table == "sec_metric_year":
            for index in range(METRIC_YEAR_SLICES):
                sql = schema.render(
                    statements[table], db=colour, slices=METRIC_YEAR_SLICES, slice=index
                )
                client.execute(sql, LOAD_SETTINGS)
        else:
            client.execute(schema.render(statements[table], db=colour, **values), LOAD_SETTINGS)
        seconds = round(time.monotonic() - started, 1)
        rows = int(client.query(f"SELECT count() FROM {colour}.{table}")[0][0] or 0)
        loaded[table] = {
            "snapshot": snapshots.get(source) if source else None,
            "rows": rows,
            "seconds": seconds,
        }
        log(f"  loaded {colour}.{table}: rows={rows:,} seconds={seconds}")
        # Replacing and collapsing engines may already have dropped rows of the derived tables.
        if table in FULL_COPIES and source is not None and rows != row_counts[source]:
            raise RuntimeError(
                f"{colour}.{table} has {rows} rows, the publication says {row_counts[source]}"
            )
    for name in schema.load_statements(schema.DICTIONARIES_FILE):
        client.execute(f"SYSTEM RELOAD DICTIONARY {colour}.{name}")
    return loaded


def out_of_range_periods(trino: QueryFn, snapshot_id: int) -> int:
    """Facts with a period date that ClickHouse Date32 (1900 to 2299) cannot hold."""
    sql = (
        f"SELECT count(*) FROM {snapshot_table(verify.FACTS, snapshot_id)} "
        "WHERE period_end < DATE '1900-01-01' OR period_end > DATE '2299-12-31' "
        "OR period_start < DATE '1900-01-01' OR period_start > DATE '2299-12-30'"
    )
    return int(trino(sql)[0][0])


@dataclass(frozen=True)
class RebuildOutcome:
    ok: bool
    build_id: str
    colour: str
    checks: list[CheckResult]
    error: str | None = None


def rebuild(
    client: ClickHouseClient,
    store: ServingStore,
    trino: QueryFn,
    lake: LakeSettings,
    *,
    log: Callable[[str], None] = print,
) -> RebuildOutcome:
    """Build and verify the idle colour; the live colour changes only when every check passes."""
    store.migrate()
    with store.rebuild_lock():
        publications = store.current_publications()
        missing = [name for name in verify.REQUIRED_TABLES if name not in publications]
        if missing:
            raise RuntimeError(f"not published yet: {', '.join(missing)}")
        snapshots = {name: publications[name].snapshot_id for name in verify.REQUIRED_TABLES}
        row_counts = {name: publications[name].row_count for name in verify.REQUIRED_TABLES}

        previous = live_colour(client)
        colour = idle_colour(previous)
        build_id = f"serving-{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}-{uuid.uuid4().hex[:6]}"
        details: dict[str, Any] = {"snapshots": snapshots}
        store.start_build(build_id, colour, datetime.now(timezone.utc))
        log(f"[rebuild] {build_id} live={previous or 'none'} building={colour}")
        checks: list[CheckResult] = []
        try:
            clamped = out_of_range_periods(trino, snapshots[verify.FACTS])
            details["facts_with_dates_outside_date32"] = clamped
            if clamped:
                log(f"  WARNING {clamped} fact(s) have a period date outside 1900..2299 (Date32 range)")
            create_colour(client, colour)
            client.execute("DROP DATABASE IF EXISTS lake SYNC")
            lake_error: Exception | None = None
            try:
                client.execute(create_lake_sql(lake), {"allow_database_iceberg": 1}, secret=True)
                details["tables"] = load_colour(client, colour, snapshots, row_counts, log)
            except Exception as exc:
                lake_error = exc
                raise
            finally:
                try:
                    client.execute("DROP DATABASE IF EXISTS lake SYNC")
                except ClickHouseError:
                    if lake_error is None:
                        raise
            checks = verify.verify_colour(client, trino, colour, snapshots)
            for check in checks:
                log(f"  {check.line()}")
            details["checks"] = [{"name": c.name, "ok": c.ok, "detail": c.detail} for c in checks]
            failed = [check.name for check in checks if not check.ok]
            if failed:
                raise RuntimeError(f"verification failed: {', '.join(failed)}")
            try:
                switch_views(client, colour)
            except ClickHouseError:
                # Users must not see views split over two colours: put the moved ones back.
                if previous is not None:
                    switch_views(client, previous)
                raise
            view_check = verify.check_serving_views(client, colour)
            log(f"  {view_check.line()}")
            if not view_check.ok:
                if previous is not None:
                    switch_views(client, previous)
                raise RuntimeError(f"view switch incomplete: {view_check.detail}")
        except Exception as exc:
            details["error"] = str(exc)
            store.finish_build(build_id, "failed", datetime.now(timezone.utc), details)
            return RebuildOutcome(False, build_id, colour, checks, str(exc))
        store.finish_build(build_id, "success", datetime.now(timezone.utc), details)
        return RebuildOutcome(True, build_id, colour, checks)
