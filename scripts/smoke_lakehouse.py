"""Lakehouse smoke test: Trino -> Iceberg REST -> object store round trip.

Creates iceberg.smoke, a table with DECIMAL(38,4), inserts 3 rows, reads them back with exact
equality, checks an Iceberg snapshot exists, then cleans up. Exits non-zero on any failure.
"""

from __future__ import annotations

import os
import sys
import time
from decimal import Decimal

import trino

SCHEMA = "smoke"
TABLE = "t"
ROWS = [(1, Decimal("100.0001")), (2, Decimal("250.5000")), (3, Decimal("-0.2501"))]
EXPECTED_SUM = Decimal("350.2500")


def connect(schema: str | None = None) -> trino.dbapi.Connection:
    return trino.dbapi.connect(
        host=os.getenv("TRINO_HOST", "localhost"),
        port=int(os.getenv("TRINO_PORT", "8080")),
        user=os.getenv("TRINO_USER", "ledgerflow"),
        catalog="iceberg",
        schema=schema,
    )


def run(cur: trino.dbapi.Cursor, sql: str) -> list[tuple]:
    cur.execute(sql)
    return [tuple(r) for r in cur.fetchall()]


def wait_ready(timeout_s: int = 120) -> None:
    deadline = time.monotonic() + timeout_s
    last: Exception | None = None
    while time.monotonic() < deadline:
        try:
            run(connect().cursor(), "SELECT 1")
            return
        except Exception as exc:  # noqa: BLE001 - retry on any connection-level failure
            last = exc
            time.sleep(3)
    raise RuntimeError(f"Trino not ready after {timeout_s}s: {last}")


def check(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


def main() -> int:
    started = time.monotonic()
    report: list[str] = []
    wait_ready()
    conn = connect()
    cur = conn.cursor()
    fq = f"iceberg.{SCHEMA}.{TABLE}"
    failure: Exception | None = None
    try:
        run(cur, f"DROP TABLE IF EXISTS {fq}")
        run(cur, f"CREATE SCHEMA IF NOT EXISTS iceberg.{SCHEMA}")
        run(cur, f"CREATE TABLE {fq} (id INTEGER, amount DECIMAL(38,4)) WITH (format = 'PARQUET')")
        report.append("created schema + table (amount DECIMAL(38,4))")

        values = ", ".join(f"({i}, DECIMAL '{a}')" for i, a in ROWS)
        run(cur, f"INSERT INTO {fq} VALUES {values}")
        report.append(f"inserted {len(ROWS)} rows")

        got = run(cur, f"SELECT id, amount FROM {fq} ORDER BY id")
        check(got == ROWS, f"row mismatch: expected {ROWS}, got {got}")
        report.append(f"read back exact values: {[(i, str(a)) for i, a in got]}")

        total = run(cur, f"SELECT sum(amount) FROM {fq}")[0][0]
        check(total == EXPECTED_SUM, f"sum mismatch: expected {EXPECTED_SUM}, got {total}")
        report.append(f"sum(amount) = {total} (exact)")

        snaps = run(cur, f'SELECT snapshot_id, operation FROM iceberg.{SCHEMA}."{TABLE}$snapshots"')
        check(len(snaps) >= 1, "no Iceberg snapshot found")
        report.append(f"iceberg snapshots: {len(snaps)} (operation={snaps[-1][1]})")
    except Exception as exc:  # noqa: BLE001 - report then fail after cleanup
        failure = exc
    finally:
        try:
            run(cur, f"DROP TABLE IF EXISTS {fq}")
            run(cur, f"DROP SCHEMA IF EXISTS iceberg.{SCHEMA}")
            report.append("dropped table + schema")
        except Exception as exc:  # noqa: BLE001
            failure = failure or exc
            report.append(f"cleanup failed: {exc}")

    print("== lakehouse smoke ==")
    for line in report:
        print(f"  ok  {line}")
    elapsed = time.monotonic() - started
    if failure is not None:
        print(f"FAIL ({elapsed:.1f}s): {type(failure).__name__}: {failure}", file=sys.stderr)
        return 1
    print(f"PASS ({elapsed:.1f}s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
