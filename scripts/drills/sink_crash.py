"""Failure drill: SIGKILL the Spark streaming sink, verify stall detection, and verify lossless recovery."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol, TextIO

from ledgerflow.metrics.stream import read_sink_stream_state
from ledgerflow.ops.domains import (
    CATALOG,
    SCHEMA_STREAM,
    STREAM_BATCHES_TABLE,
    STREAM_TRADES_TABLE,
)
from ledgerflow.ops.store import utcnow
from ledgerflow.ops.warehouse import TrinoWarehouse, Warehouse

try:
    from scripts.drills import common
except ModuleNotFoundError:  # pragma: no cover - direct script invocation fallback
    import common  # type: ignore[no-redef]

SINK_SERVICE = "spark-stream"
STREAM_PROFILES: tuple[str, ...] = ("core", "stream")
DEFAULT_HOLD_SECONDS = 35.0
DEFAULT_RECOVERY_TIMEOUT_SECONDS = 120.0

SPEC = common.DrillSpec(
    name="sink_crash",
    what_it_breaks=(
        "Sends SIGKILL (`docker compose kill -s KILL spark-stream`) to the running Spark Structured "
        "Streaming sink container and holds it stopped past one 30-second micro-batch interval."
    ),
    expected_detection=(
        "spark-stream leaves the running state and `read_sink_stream_state` reports "
        "`last_batch_age_seconds` exceeding the hold window while producer traffic continues in Redpanda."
    ),
    restoration=(
        "Restarts `spark-stream` from its persisted Kafka/Iceberg checkpoint, waits for a new batch commit, "
        "and verifies 0 duplicate `(product_id, trade_id)` keys and 0 new `trade_id` gaps."
    ),
)


class SinkIntegrityWarehouse(Warehouse, Protocol):
    """Warehouse protocol extended with streaming sink integrity queries."""

    def stream_integrity_counts(self) -> tuple[int, int, int, int]:
        """Return `(total_rows, duplicate_rows, total_missing_ids, max_batch_id)`."""
        ...


class TrinoSinkIntegrityAdapter:
    """Adapts `TrinoWarehouse` with SQL queries for `stream.coinbase_trades` gap/duplicate checks."""

    def __init__(self, warehouse: TrinoWarehouse) -> None:
        self._wh = warehouse
        self._fq_trades = f"{CATALOG}.{SCHEMA_STREAM}.{STREAM_TRADES_TABLE}"
        self._fq_batches = f"{CATALOG}.{SCHEMA_STREAM}.{STREAM_BATCHES_TABLE}"

    def __getattr__(self, name: str) -> Any:
        return getattr(self._wh, name)

    def stream_integrity_counts(self) -> tuple[int, int, int, int]:
        sql = (
            "WITH per_prod AS ("
            "SELECT product_id, count(*) AS total_rows, count(distinct trade_id) AS distinct_ids, "
            "coalesce(max(trade_id) - min(trade_id) + 1 - count(distinct trade_id), 0) AS missing_ids "
            f"FROM {self._fq_trades} GROUP BY product_id"
            ") "
            "SELECT coalesce(sum(total_rows), 0), "
            "coalesce(sum(total_rows - distinct_ids), 0), "
            "coalesce(sum(missing_ids), 0), "
            f"(SELECT coalesce(max(batch_id), -1) FROM {self._fq_batches}) "
            "FROM per_prod"
        )
        row = self._wh._query_one(sql)
        if row is None:
            return (0, 0, 0, -1)
        return (int(row[0]), int(row[1]), int(row[2]), int(row[3]))


@dataclass(frozen=True)
class _SinkDrillState:
    sink_running: bool
    trade_rows: int
    duplicate_rows: int
    missing_ids: int
    max_batch_id: int
    batch_age_seconds: float | None


def run_sink_crash_drill(
    *,
    yes: bool,
    compose: common.ComposeClient,
    warehouse: SinkIntegrityWarehouse,
    hold_seconds: float = DEFAULT_HOLD_SECONDS,
    recovery_timeout_s: float = DEFAULT_RECOVERY_TIMEOUT_SECONDS,
    now_fn: Callable[[], datetime] = utcnow,
    clock_fn: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    def _snapshot() -> _SinkDrillState:
        running = compose.is_service_running(SINK_SERVICE, profiles=STREAM_PROFILES)
        trades_exist = warehouse.table_exists(SCHEMA_STREAM, STREAM_TRADES_TABLE)
        batches_exist = warehouse.table_exists(SCHEMA_STREAM, STREAM_BATCHES_TABLE)
        common.expect(
            trades_exist and batches_exist,
            "stream.coinbase_trades or stream.sink_batches does not exist; start profile `stream` first",
        )
        total, dupes, gaps, max_batch = warehouse.stream_integrity_counts()
        probe = read_sink_stream_state(warehouse, now=now_fn())
        return _SinkDrillState(
            sink_running=running,
            trade_rows=total,
            duplicate_rows=dupes,
            missing_ids=gaps,
            max_batch_id=max_batch,
            batch_age_seconds=probe.last_batch_age_seconds,
        )

    def record_before() -> _SinkDrillState:
        state = _snapshot()
        common.expect(state.sink_running, f"{SINK_SERVICE} is not running before drill")
        common.expect(state.duplicate_rows == 0, f"pre-existing duplicates found: {state.duplicate_rows}")
        common.expect(
            state.batch_age_seconds is not None,
            "stream.sink_batches has no committed batch yet; wait for initial micro-batch first",
        )
        return state

    def inject_and_detect(_before: _SinkDrillState) -> list[str]:
        compose.kill_service(SINK_SERVICE, signal_name="KILL", profiles=STREAM_PROFILES)
        common.wait_until(
            lambda: not compose.is_service_running(SINK_SERVICE, profiles=STREAM_PROFILES),
            description=f"{SINK_SERVICE} to stop after SIGKILL",
            timeout_s=15.0,
            interval_s=0.5,
            clock=clock_fn,
            sleep=sleep_fn,
        )
        if hold_seconds > 0:
            sleep_fn(hold_seconds)
        probe = read_sink_stream_state(warehouse, now=now_fn())
        age = probe.last_batch_age_seconds
        common.expect(
            age is not None and age >= hold_seconds,
            f"expected last_batch_age_seconds >= {hold_seconds:.1f}s while sink killed, got {age}",
        )
        return [
            f"{SINK_SERVICE} terminated via SIGKILL",
            f"sink batch age grew to {age:.1f}s (>= {hold_seconds:.1f}s threshold)",
        ]

    def restore(before: _SinkDrillState) -> None:
        compose.start_service(SINK_SERVICE, profiles=STREAM_PROFILES)
        common.wait_until(
            lambda: compose.is_service_running(SINK_SERVICE, profiles=STREAM_PROFILES),
            description=f"{SINK_SERVICE} container to resume running",
            timeout_s=recovery_timeout_s,
            interval_s=1.0,
            clock=clock_fn,
            sleep=sleep_fn,
        )

        def _recovered() -> bool:
            _total, _dupes, _gaps, max_batch = warehouse.stream_integrity_counts()
            if max_batch > before.max_batch_id:
                return True
            probe = read_sink_stream_state(warehouse, now=now_fn())
            return (
                probe.last_batch_age_seconds is not None
                and probe.last_batch_age_seconds < hold_seconds
            )

        common.wait_until(
            _recovered,
            description="spark-stream to commit a post-recovery micro-batch",
            timeout_s=recovery_timeout_s,
            interval_s=2.0,
            clock=clock_fn,
            sleep=sleep_fn,
        )

    def record_after(_before: _SinkDrillState) -> _SinkDrillState:
        return _snapshot()

    def verify_restored(before: _SinkDrillState, after: _SinkDrillState) -> None:
        common.expect(after.sink_running, f"{SINK_SERVICE} is not running after restoration")
        common.expect(
            after.duplicate_rows == 0,
            f"duplicate (product_id, trade_id) rows after crash recovery: {after.duplicate_rows}",
        )
        common.expect(
            after.missing_ids <= before.missing_ids,
            f"new trade_id gaps after crash recovery: before={before.missing_ids}, after={after.missing_ids}",
        )
        common.expect(
            after.trade_rows >= before.trade_rows,
            f"trade count decreased after recovery ({after.trade_rows} < {before.trade_rows})",
        )

    def build_rows(before: _SinkDrillState, after: _SinkDrillState) -> list[common.TableRow]:
        b_age = f"{before.batch_age_seconds:.1f}s" if before.batch_age_seconds is not None else "n/a"
        a_age = f"{after.batch_age_seconds:.1f}s" if after.batch_age_seconds is not None else "n/a"
        return [
            common.TableRow("spark-stream running", str(before.sink_running), str(after.sink_running)),
            common.TableRow("stream.coinbase_trades rows", str(before.trade_rows), str(after.trade_rows)),
            common.TableRow("duplicate trade keys", str(before.duplicate_rows), str(after.duplicate_rows)),
            common.TableRow("missing trade_ids in span", str(before.missing_ids), str(after.missing_ids)),
            common.TableRow("max sink batch_id", str(before.max_batch_id), str(after.max_batch_id)),
            common.TableRow("last batch age", b_age, a_age),
        ]

    return common.execute_drill(
        SPEC,
        yes=yes,
        record_before=record_before,
        inject_and_detect=inject_and_detect,
        restore=restore,
        record_after=record_after,
        verify_restored=verify_restored,
        build_rows=build_rows,
        out=out,
        err=err,
    )


def main(argv: list[str] | None = None) -> int:
    parser = common.build_drill_arg_parser(SPEC)
    parser.add_argument(
        "--hold-seconds",
        type=float,
        default=DEFAULT_HOLD_SECONDS,
        help=f"seconds to hold spark-stream down before restarting (default: {DEFAULT_HOLD_SECONDS})",
    )
    args = parser.parse_args(argv)
    if args.hold_seconds < 0:
        print("usage error: --hold-seconds must be >= 0", file=sys.stderr)
        return 2
    if not args.yes:
        return run_sink_crash_drill(
            yes=False,
            compose=None,  # type: ignore[arg-type]
            warehouse=None,  # type: ignore[arg-type]
        )
    compose = common.ComposeClient(compose_file=args.compose_file, env_file=args.env_file)
    warehouse = TrinoSinkIntegrityAdapter(TrinoWarehouse.from_env(args.env_file))
    return run_sink_crash_drill(
        yes=True,
        compose=compose,
        warehouse=warehouse,
        hold_seconds=args.hold_seconds,
    )


if __name__ == "__main__":
    sys.exit(main())
