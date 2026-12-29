"""Read-only Trino access for verification and benchmarks."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from ledgerflow.ops.warehouse import load_trino_settings

QueryFn = Callable[[str], list[tuple[Any, ...]]]


def trino_query_fn(env_file: Path = Path(".env")) -> QueryFn:
    """A function running one SELECT on the configured Trino and returning its rows."""
    settings = load_trino_settings(env_file)
    connection: list[Any] = []

    def run(sql: str) -> list[tuple[Any, ...]]:
        if not connection:
            import trino

            connection.append(
                trino.dbapi.connect(
                    host=settings.host, port=settings.port, user=settings.user, catalog=settings.catalog
                )
            )
        cursor = connection[0].cursor()
        cursor.execute(sql)
        return [tuple(row) for row in cursor.fetchall()]

    return run


def snapshot_table(qualified_name: str, snapshot_id: int) -> str:
    """`iceberg.<schema>.<table> FOR VERSION AS OF <id>`."""
    schema, _, name = qualified_name.partition(".")
    if not schema.isidentifier() or not name.isidentifier():
        raise ValueError(f"invalid table name: {qualified_name!r}")
    if isinstance(snapshot_id, bool) or not isinstance(snapshot_id, int):
        raise ValueError(f"snapshot_id must be an integer, got {snapshot_id!r}")
    return f"iceberg.{schema}.{name} FOR VERSION AS OF {snapshot_id}"
