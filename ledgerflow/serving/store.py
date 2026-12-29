"""Build history in Postgres (`ops.serving_builds`) and the lock keeping rebuilds from overlapping."""

from __future__ import annotations

import json
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from ledgerflow.ops.store import PostgresOpsStore, PublicationRecord, resolve_ops_dsn
from ledgerflow.serving.schema import check_colour

BUILD_STATUSES = frozenset({"running", "success", "failed"})

_DDL = (
    "CREATE SCHEMA IF NOT EXISTS ops",
    """
    CREATE TABLE IF NOT EXISTS ops.serving_builds (
        build_id TEXT PRIMARY KEY,
        colour TEXT NOT NULL,
        started_at TIMESTAMPTZ NOT NULL,
        finished_at TIMESTAMPTZ,
        status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed')),
        details JSONB NOT NULL DEFAULT '{}'::jsonb
    )
    """,
)
_INSERT_SQL = """
INSERT INTO ops.serving_builds (build_id, colour, started_at, status)
VALUES (%s, %s, %s, 'running')
"""
_FINISH_SQL = """
UPDATE ops.serving_builds SET finished_at = %s, status = %s, details = %s::jsonb WHERE build_id = %s
"""
_LATEST_SQL = """
SELECT details FROM ops.serving_builds
WHERE colour = %s AND status = 'success'
ORDER BY finished_at DESC
LIMIT 1
"""
_LOCK_SQL = "SELECT pg_try_advisory_lock(hashtext('ledgerflow.serving.rebuild'))"
_UNLOCK_SQL = "SELECT pg_advisory_unlock(hashtext('ledgerflow.serving.rebuild'))"


class ServingStore:
    """Postgres access of the serving layer (psycopg is imported lazily)."""

    def __init__(self, dsn: str, *, connect_fn: Any = None) -> None:
        self._dsn = dsn
        self._connect_fn = connect_fn

    @classmethod
    def from_env(cls, env_file: Path = Path(".env")) -> ServingStore:
        return cls(resolve_ops_dsn(env_file))

    def _connect(self) -> Any:
        if self._connect_fn is not None:
            return self._connect_fn(self._dsn)
        import psycopg

        return psycopg.connect(self._dsn)

    def _run(self, sql: str, args: tuple[Any, ...] = ()) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(sql, args or None)

    def migrate(self) -> None:
        for statement in _DDL:
            self._run(statement)

    def current_publications(self) -> dict[str, PublicationRecord]:
        return PostgresOpsStore(self._dsn, connect_fn=self._connect_fn).get_current_publications()

    @contextmanager
    def rebuild_lock(self) -> Iterator[None]:
        """Hold a session advisory lock; fail at once when another rebuild holds it."""
        with self._connect() as conn:
            conn.autocommit = True
            with conn.cursor() as cur:
                cur.execute(_LOCK_SQL)
                row = cur.fetchone()
            if not row or not row[0]:
                raise RuntimeError("another serving rebuild is running")
            try:
                yield
            finally:
                with conn.cursor() as cur:
                    cur.execute(_UNLOCK_SQL)

    def start_build(self, build_id: str, colour: str, started_at: datetime) -> None:
        self._run(_INSERT_SQL, (build_id, check_colour(colour), started_at))

    def finish_build(
        self, build_id: str, status: str, finished_at: datetime, details: dict[str, Any]
    ) -> None:
        if status not in BUILD_STATUSES:
            raise ValueError(f"invalid build status: {status!r}")
        self._run(_FINISH_SQL, (finished_at, status, json.dumps(details), build_id))

    def latest_success(self, colour: str) -> dict[str, Any] | None:
        """Details of the newest successful build of a colour, or None."""
        check_colour(colour)
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_LATEST_SQL, (colour,))
                row = cur.fetchone()
        if not row or row[0] is None:
            return None
        return json.loads(row[0]) if isinstance(row[0], str) else dict(row[0])
