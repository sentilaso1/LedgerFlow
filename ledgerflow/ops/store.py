"""Postgres `ops` metadata store: idempotent DDL, upserts, and queries."""

from __future__ import annotations

import os
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

from ledgerflow.ingest import load_env_file

RUN_STATUSES: frozenset[str] = frozenset({"running", "success", "failed"})
RECON_STATUSES: frozenset[str] = frozenset({"ok", "failed"})


def utcnow() -> datetime:
    """Return the current UTC timestamp."""
    return datetime.now(timezone.utc)


def resolve_ops_dsn(env_file: Path = Path(".env")) -> str:
    """Resolve Postgres DSN from `LEDGERFLOW_OPS_DSN` or `POSTGRES_*` settings."""
    file_values = load_env_file(env_file)

    def get(key: str, default: str) -> str:
        return os.environ.get(key) or file_values.get(key) or default

    explicit = get("LEDGERFLOW_OPS_DSN", "").strip()
    if explicit:
        return explicit

    user = quote(get("POSTGRES_USER", "ledgerflow"), safe="")
    password = quote(get("POSTGRES_PASSWORD", "ledgerflow-dev-pg"), safe="")
    host = get("POSTGRES_HOST", "127.0.0.1")
    port = int(get("POSTGRES_PORT", "5433"))
    dbname = quote(get("POSTGRES_DB", "ledgerflow"), safe="")
    return f"postgresql://{user}:{password}@{host}:{port}/{dbname}"


@dataclass(frozen=True)
class PipelineRun:
    run_id: str
    domain: str
    trigger: str
    status: str
    started_at: datetime
    finished_at: datetime | None = None
    error: str | None = None


@dataclass(frozen=True)
class ReconciliationRecord:
    run_id: str
    dataset: str
    source_rows: int | None
    bronze_rows: int | None
    accountable_rows: int | None
    silver_rows: int | None
    quarantine_rows: int | None
    difference: int
    status: str
    note: str | None
    checked_at: datetime


@dataclass(frozen=True)
class DqRecord:
    run_id: str
    node: str
    resource_type: str
    status: str
    failures: int | None
    execution_seconds: float
    message: str | None


@dataclass(frozen=True)
class SlaRecord:
    run_id: str
    dataset: str
    basis: str
    observed_at: datetime | None
    age_hours: Decimal | None
    sla_hours: Decimal
    met: bool
    checked_at: datetime


@dataclass(frozen=True)
class PublicationRecord:
    run_id: str
    domain: str
    table_name: str
    snapshot_id: int
    row_count: int
    reason: str
    published_at: datetime
    id: int | None = None


OPS_DDL_STATEMENTS: tuple[str, ...] = (
    "CREATE SCHEMA IF NOT EXISTS ops",
    """
    CREATE TABLE IF NOT EXISTS ops.pipeline_runs (
        run_id TEXT PRIMARY KEY,
        domain TEXT NOT NULL,
        trigger TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('running', 'success', 'failed')),
        started_at TIMESTAMPTZ NOT NULL,
        finished_at TIMESTAMPTZ,
        error TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ops.reconciliation_results (
        run_id TEXT NOT NULL,
        dataset TEXT NOT NULL,
        source_rows BIGINT,
        bronze_rows BIGINT,
        accountable_rows BIGINT,
        silver_rows BIGINT,
        quarantine_rows BIGINT,
        difference BIGINT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('ok', 'failed')),
        note TEXT,
        checked_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (run_id, dataset)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ops.dq_results (
        run_id TEXT NOT NULL,
        node TEXT NOT NULL,
        resource_type TEXT NOT NULL,
        status TEXT NOT NULL,
        failures BIGINT,
        execution_seconds NUMERIC,
        message TEXT,
        PRIMARY KEY (run_id, node)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ops.sla_results (
        run_id TEXT NOT NULL,
        dataset TEXT NOT NULL,
        basis TEXT NOT NULL,
        observed_at TIMESTAMPTZ,
        age_hours NUMERIC,
        sla_hours NUMERIC NOT NULL,
        met BOOLEAN NOT NULL,
        checked_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (run_id, dataset)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ops.publications (
        id BIGSERIAL PRIMARY KEY,
        run_id TEXT NOT NULL,
        domain TEXT NOT NULL,
        table_name TEXT NOT NULL,
        snapshot_id BIGINT NOT NULL,
        row_count BIGINT NOT NULL,
        reason TEXT NOT NULL,
        published_at TIMESTAMPTZ NOT NULL,
        UNIQUE (run_id, table_name, reason)
    )
    """,
    # One row per run that passed its time limit while still running. `airflow_run_id` is Airflow's id: a run that
    # waits for its turn has no row in ops.pipeline_runs yet.
    """
    CREATE TABLE IF NOT EXISTS ops.late_runs (
        domain TEXT NOT NULL,
        airflow_run_id TEXT NOT NULL,
        limit_minutes INTEGER NOT NULL,
        recorded_at TIMESTAMPTZ NOT NULL,
        PRIMARY KEY (domain, airflow_run_id)
    )
    """,
    """
    CREATE OR REPLACE VIEW ops.current_publications AS
    SELECT DISTINCT ON (table_name)
        id,
        run_id,
        domain,
        table_name,
        snapshot_id,
        row_count,
        reason,
        published_at
    FROM ops.publications
    ORDER BY table_name, published_at DESC, id DESC
    """,
)

_UPSERT_RUN_SQL = """
INSERT INTO ops.pipeline_runs (run_id, domain, trigger, status, started_at, finished_at, error)
VALUES (%s, %s, %s, 'running', %s, NULL, NULL)
ON CONFLICT (run_id) DO UPDATE SET
    domain = EXCLUDED.domain,
    trigger = EXCLUDED.trigger,
    status = 'running',
    started_at = EXCLUDED.started_at,
    finished_at = NULL,
    error = NULL
"""

_INSERT_LATE_RUN_SQL = """
INSERT INTO ops.late_runs (domain, airflow_run_id, limit_minutes, recorded_at)
VALUES (%s, %s, %s, %s)
ON CONFLICT (domain, airflow_run_id) DO NOTHING
"""

_FINISH_RUN_SQL = """
UPDATE ops.pipeline_runs
SET status = %s, finished_at = %s, error = %s
WHERE run_id = %s
RETURNING run_id, domain, trigger, status, started_at, finished_at, error
"""

_GET_RUN_SQL = """
SELECT run_id, domain, trigger, status, started_at, finished_at, error
FROM ops.pipeline_runs
WHERE run_id = %s
"""

_LAST_SUCCESS_RUN_SQL = """
SELECT max(finished_at)
FROM ops.pipeline_runs
WHERE domain = %s AND status = 'success'
"""

_OTHER_ACTIVE_RUNS_SQL = """
SELECT run_id
FROM ops.pipeline_runs
WHERE status = 'running' AND run_id <> %s AND domain <> 'crypto' AND started_at > %s
ORDER BY started_at
"""

_LATEST_FINISHED_STATUS_SQL = """
SELECT status
FROM ops.pipeline_runs
WHERE domain = %s AND status <> 'running'
ORDER BY finished_at DESC
LIMIT 1
"""

_UPSERT_RECON_SQL = """
INSERT INTO ops.reconciliation_results (
    run_id, dataset, source_rows, bronze_rows, accountable_rows,
    silver_rows, quarantine_rows, difference, status, note, checked_at
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (run_id, dataset) DO UPDATE SET
    source_rows = EXCLUDED.source_rows,
    bronze_rows = EXCLUDED.bronze_rows,
    accountable_rows = EXCLUDED.accountable_rows,
    silver_rows = EXCLUDED.silver_rows,
    quarantine_rows = EXCLUDED.quarantine_rows,
    difference = EXCLUDED.difference,
    status = EXCLUDED.status,
    note = EXCLUDED.note,
    checked_at = EXCLUDED.checked_at
"""

_GET_RECON_SQL = """
SELECT
    run_id, dataset, source_rows, bronze_rows, accountable_rows,
    silver_rows, quarantine_rows, difference, status, note, checked_at
FROM ops.reconciliation_results
WHERE run_id = %s
ORDER BY dataset
"""

_UPSERT_DQ_SQL = """
INSERT INTO ops.dq_results (
    run_id, node, resource_type, status, failures, execution_seconds, message
)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (run_id, node) DO UPDATE SET
    resource_type = EXCLUDED.resource_type,
    status = EXCLUDED.status,
    failures = EXCLUDED.failures,
    execution_seconds = EXCLUDED.execution_seconds,
    message = EXCLUDED.message
"""

_GET_DQ_SQL = """
SELECT run_id, node, resource_type, status, failures, execution_seconds, message
FROM ops.dq_results
WHERE run_id = %s
ORDER BY node
"""

_UPSERT_SLA_SQL = """
INSERT INTO ops.sla_results (
    run_id, dataset, basis, observed_at, age_hours, sla_hours, met, checked_at
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (run_id, dataset) DO UPDATE SET
    basis = EXCLUDED.basis,
    observed_at = EXCLUDED.observed_at,
    age_hours = EXCLUDED.age_hours,
    sla_hours = EXCLUDED.sla_hours,
    met = EXCLUDED.met,
    checked_at = EXCLUDED.checked_at
"""

_GET_SLA_SQL = """
SELECT run_id, dataset, basis, observed_at, age_hours, sla_hours, met, checked_at
FROM ops.sla_results
WHERE run_id = %s
ORDER BY dataset
"""

_UPSERT_PUB_SQL = """
INSERT INTO ops.publications (
    run_id, domain, table_name, snapshot_id, row_count, reason, published_at
)
VALUES (%s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (run_id, table_name, reason) DO UPDATE SET
    domain = EXCLUDED.domain,
    snapshot_id = EXCLUDED.snapshot_id,
    row_count = EXCLUDED.row_count,
    published_at = EXCLUDED.published_at
"""

_GET_RUN_PUBS_SQL = """
SELECT id, run_id, domain, table_name, snapshot_id, row_count, reason, published_at
FROM ops.publications
WHERE run_id = %s
ORDER BY table_name, id
"""

_GET_CURRENT_PUBS_SQL = """
SELECT id, run_id, domain, table_name, snapshot_id, row_count, reason, published_at
FROM ops.current_publications
ORDER BY table_name
"""


class OpsStore(Protocol):
    """Interface for persisting and reading orchestration metadata."""

    def migrate(self) -> None: ...

    def start_run(
        self, run_id: str, domain: str, trigger: str, started_at: datetime
    ) -> PipelineRun: ...

    def finish_run(
        self, run_id: str, status: str, finished_at: datetime, error: str | None = None
    ) -> PipelineRun: ...

    def get_run(self, run_id: str) -> PipelineRun | None: ...

    def last_successful_run_at(self, domain: str) -> datetime | None: ...

    def other_active_runs(self, run_id: str, since: datetime) -> list[str]: ...

    def latest_finished_status(self, domain: str) -> str | None: ...

    def record_late_run(
        self, domain: str, airflow_run_id: str, limit_minutes: int, recorded_at: datetime
    ) -> None: ...

    def upsert_reconciliation_results(self, records: Sequence[ReconciliationRecord]) -> None: ...

    def get_reconciliation_results(self, run_id: str) -> list[ReconciliationRecord]: ...

    def upsert_dq_results(self, records: Sequence[DqRecord]) -> None: ...

    def get_dq_results(self, run_id: str) -> list[DqRecord]: ...

    def upsert_sla_results(self, records: Sequence[SlaRecord]) -> None: ...

    def get_sla_results(self, run_id: str) -> list[SlaRecord]: ...

    def record_publications(self, records: Sequence[PublicationRecord]) -> None: ...

    def get_run_publications(self, run_id: str) -> list[PublicationRecord]: ...

    def get_current_publications(self) -> dict[str, PublicationRecord]: ...


def _row_to_pub(row: Sequence[Any]) -> PublicationRecord:
    return PublicationRecord(
        id=int(row[0]),
        run_id=str(row[1]),
        domain=str(row[2]),
        table_name=str(row[3]),
        snapshot_id=int(row[4]),
        row_count=int(row[5]),
        reason=str(row[6]),
        published_at=row[7],
    )


class PostgresOpsStore:
    """Postgres implementation of `OpsStore` using `psycopg` v3 (lazily imported)."""

    def __init__(self, dsn: str, *, connect_fn: Any = None) -> None:
        self._dsn = dsn
        self._connect_fn = connect_fn

    @classmethod
    def from_env(cls, env_file: Path = Path(".env")) -> PostgresOpsStore:
        return cls(resolve_ops_dsn(env_file))

    def _connect(self) -> Any:
        if self._connect_fn is not None:
            return self._connect_fn(self._dsn)
        import psycopg

        return psycopg.connect(self._dsn)

    def migrate(self) -> None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                for statement in OPS_DDL_STATEMENTS:
                    cur.execute(statement)

    def start_run(
        self, run_id: str, domain: str, trigger: str, started_at: datetime
    ) -> PipelineRun:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_UPSERT_RUN_SQL, (run_id, domain, trigger, started_at))
        return PipelineRun(
            run_id=run_id,
            domain=domain,
            trigger=trigger,
            status="running",
            started_at=started_at,
        )

    def finish_run(
        self, run_id: str, status: str, finished_at: datetime, error: str | None = None
    ) -> PipelineRun:
        if status not in ("success", "failed"):
            raise ValueError(f"terminal status must be 'success' or 'failed', got {status!r}")
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_FINISH_RUN_SQL, (status, finished_at, error, run_id))
                row = cur.fetchone()
        if row is None:
            raise KeyError(f"unknown run_id: {run_id!r}")
        return PipelineRun(
            run_id=row[0],
            domain=row[1],
            trigger=row[2],
            status=row[3],
            started_at=row[4],
            finished_at=row[5],
            error=row[6],
        )

    def get_run(self, run_id: str) -> PipelineRun | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_GET_RUN_SQL, (run_id,))
                row = cur.fetchone()
        if row is None:
            return None
        return PipelineRun(
            run_id=row[0],
            domain=row[1],
            trigger=row[2],
            status=row[3],
            started_at=row[4],
            finished_at=row[5],
            error=row[6],
        )

    def last_successful_run_at(self, domain: str) -> datetime | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_LAST_SUCCESS_RUN_SQL, (domain,))
                row = cur.fetchone()
        return row[0] if row and row[0] is not None else None

    def other_active_runs(self, run_id: str, since: datetime) -> list[str]:
        """Batch runs still marked running that started after `since` (older ones are treated as crashed)."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_OTHER_ACTIVE_RUNS_SQL, (run_id, since))
                return [str(r[0]) for r in cur.fetchall()]

    def latest_finished_status(self, domain: str) -> str | None:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_LATEST_FINISHED_STATUS_SQL, (domain,))
                row = cur.fetchone()
        return str(row[0]) if row else None

    def record_late_run(
        self, domain: str, airflow_run_id: str, limit_minutes: int, recorded_at: datetime
    ) -> None:
        """Record once that a run passed its time limit. The first record is kept when Airflow repeats the call."""
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_INSERT_LATE_RUN_SQL, (domain, airflow_run_id, limit_minutes, recorded_at))

    def upsert_reconciliation_results(self, records: Sequence[ReconciliationRecord]) -> None:
        if not records:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                for rec in records:
                    if rec.status not in RECON_STATUSES:
                        raise ValueError(f"invalid reconciliation status: {rec.status!r}")
                    cur.execute(
                        _UPSERT_RECON_SQL,
                        (
                            rec.run_id,
                            rec.dataset,
                            rec.source_rows,
                            rec.bronze_rows,
                            rec.accountable_rows,
                            rec.silver_rows,
                            rec.quarantine_rows,
                            rec.difference,
                            rec.status,
                            rec.note,
                            rec.checked_at,
                        ),
                    )

    def get_reconciliation_results(self, run_id: str) -> list[ReconciliationRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_GET_RECON_SQL, (run_id,))
                rows = cur.fetchall()
        return [
            ReconciliationRecord(
                run_id=r[0],
                dataset=r[1],
                source_rows=int(r[2]) if r[2] is not None else None,
                bronze_rows=int(r[3]) if r[3] is not None else None,
                accountable_rows=int(r[4]) if r[4] is not None else None,
                silver_rows=int(r[5]) if r[5] is not None else None,
                quarantine_rows=int(r[6]) if r[6] is not None else None,
                difference=int(r[7]),
                status=r[8],
                note=r[9],
                checked_at=r[10],
            )
            for r in rows
        ]

    def upsert_dq_results(self, records: Sequence[DqRecord]) -> None:
        if not records:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                for rec in records:
                    cur.execute(
                        _UPSERT_DQ_SQL,
                        (
                            rec.run_id,
                            rec.node,
                            rec.resource_type,
                            rec.status,
                            rec.failures,
                            rec.execution_seconds,
                            rec.message,
                        ),
                    )

    def get_dq_results(self, run_id: str) -> list[DqRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_GET_DQ_SQL, (run_id,))
                rows = cur.fetchall()
        return [
            DqRecord(
                run_id=r[0],
                node=r[1],
                resource_type=r[2],
                status=r[3],
                failures=int(r[4]) if r[4] is not None else None,
                execution_seconds=float(r[5]) if r[5] is not None else 0.0,
                message=r[6],
            )
            for r in rows
        ]

    def upsert_sla_results(self, records: Sequence[SlaRecord]) -> None:
        if not records:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                for rec in records:
                    cur.execute(
                        _UPSERT_SLA_SQL,
                        (
                            rec.run_id,
                            rec.dataset,
                            rec.basis,
                            rec.observed_at,
                            rec.age_hours,
                            rec.sla_hours,
                            rec.met,
                            rec.checked_at,
                        ),
                    )

    def get_sla_results(self, run_id: str) -> list[SlaRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_GET_SLA_SQL, (run_id,))
                rows = cur.fetchall()
        return [
            SlaRecord(
                run_id=r[0],
                dataset=r[1],
                basis=r[2],
                observed_at=r[3],
                age_hours=Decimal(str(r[4])) if r[4] is not None else None,
                sla_hours=Decimal(str(r[5])),
                met=bool(r[6]),
                checked_at=r[7],
            )
            for r in rows
        ]

    def record_publications(self, records: Sequence[PublicationRecord]) -> None:
        if not records:
            return
        with self._connect() as conn:
            with conn.cursor() as cur:
                for rec in records:
                    cur.execute(
                        _UPSERT_PUB_SQL,
                        (
                            rec.run_id,
                            rec.domain,
                            rec.table_name,
                            rec.snapshot_id,
                            rec.row_count,
                            rec.reason,
                            rec.published_at,
                        ),
                    )

    def get_run_publications(self, run_id: str) -> list[PublicationRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_GET_RUN_PUBS_SQL, (run_id,))
                rows = cur.fetchall()
        return [_row_to_pub(r) for r in rows]

    def get_current_publications(self) -> dict[str, PublicationRecord]:
        with self._connect() as conn:
            with conn.cursor() as cur:
                cur.execute(_GET_CURRENT_PUBS_SQL)
                rows = cur.fetchall()
        return {pub.table_name: pub for pub in (_row_to_pub(r) for r in rows)}
