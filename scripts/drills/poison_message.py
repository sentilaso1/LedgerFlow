"""Failure drill: route corrupt records through an isolated topic and `STREAM_NAMESPACE` into quarantine."""

from __future__ import annotations

import json
import sys
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TextIO

from ledgerflow.ops.domains import (
    CATALOG,
    SCHEMA_STREAM,
    STREAM_BATCHES_TABLE,
    STREAM_QUARANTINE_TABLE,
    STREAM_TRADES_TABLE,
    check_ident,
)
from ledgerflow.ops.warehouse import TrinoWarehouse

try:
    from scripts.drills import common
except ModuleNotFoundError:  # pragma: no cover - direct script invocation fallback
    import common  # type: ignore[no-redef]

STREAM_PROFILES: tuple[str, ...] = ("core", "stream")

SPEC = common.DrillSpec(
    name="poison_message",
    what_it_breaks=(
        "Publishes 2 valid trades and 2 poison payloads (corrupt JSON and invalid decimal price) "
        "into an isolated Redpanda topic `drill.poison.<id>` consumed by an ephemeral Spark sink "
        "writing to isolated Iceberg namespace `drill_poison_<id>` (`STREAM_NAMESPACE`)."
    ),
    expected_detection=(
        "The isolated sink keeps running without failing the query, commits 2 valid rows to "
        "`<drill_ns>.coinbase_trades`, routes both corrupt payloads to "
        "`<drill_ns>.coinbase_trades_quarantine` with `missing_or_invalid:*` reasons, and reconciles "
        "`sink_batches.rows_invalid == 2`, and copies both payloads byte for byte to `drill.poison.<id>.dlq`, while leaving real `coinbase.matches` and `stream.*` untouched."
    ),
    restoration=(
        "Stops and removes the ephemeral sink container, drops `<drill_ns>.*` tables and namespace in "
        "Trino, and deletes the isolated topics `drill.poison.<id>` and `drill.poison.<id>.dlq` from Redpanda."
    ),
)


def build_drill_payloads() -> tuple[tuple[bytes, bytes], ...]:
    """Return 2 valid trade payloads and 2 poison payloads for the isolated topic."""
    valid_1 = json.dumps(
        {
            "trade_id": 1,
            "product_id": "BTC-USD",
            "price": "95000.25",
            "size": "0.01000000",
            "side": "buy",
            "time": "2026-12-29T12:00:00.000000Z",
            "_source": "ws",
            "_received_at": "2026-12-29T12:00:00.100000Z",
        },
        separators=(",", ":"),
    ).encode("utf-8")
    valid_2 = json.dumps(
        {
            "trade_id": 2,
            "product_id": "BTC-USD",
            "price": "95001.50",
            "size": "0.02000000",
            "side": "sell",
            "time": "2026-12-29T12:00:01.000000Z",
            "_source": "ws",
            "_received_at": "2026-12-29T12:00:01.100000Z",
        },
        separators=(",", ":"),
    ).encode("utf-8")
    # \xff is not valid UTF-8: the dead-letter copy must keep it, while the text column in the table cannot
    poison_corrupt_json = b"{not-valid-json\xff"
    poison_bad_decimal = json.dumps(
        {
            "trade_id": 3,
            "product_id": "BTC-USD",
            "price": "not-a-decimal",
            "size": "0.05000000",
            "side": "buy",
            "time": "2026-12-29T12:00:02.000000Z",
        },
        separators=(",", ":"),
    ).encode("utf-8")
    return (
        (b"BTC-USD", valid_1),
        (b"BTC-USD", poison_corrupt_json),
        (b"BTC-USD", valid_2),
        (b"BTC-USD", poison_bad_decimal),
    )


@dataclass(frozen=True)
class IsolatedNamespaceCounts:
    valid_rows: int
    quarantine_rows: int
    batch_invalid_rows: int
    reasons: tuple[str, ...]


@dataclass(frozen=True)
class DeadLetter:
    source_offset: int
    reason: str
    value: bytes


def dead_letter_name(topic: str) -> str:
    return f"{topic}.dlq"


class PoisonDrillBackend(Protocol):
    """Backend boundary for Redpanda topic, ephemeral sink container, and Trino checks."""

    def prod_stream_counts(self) -> tuple[int | None, int | None]: ...

    def namespace_exists(self, namespace: str) -> bool: ...

    def topic_exists(self, topic: str) -> bool: ...

    def create_topic_and_publish(
        self,
        topic: str,
        payloads: Sequence[tuple[bytes, bytes]],
    ) -> None: ...

    def start_isolated_sink(self, *, container_name: str, topic: str, namespace: str) -> None: ...

    def read_isolated_counts(self, namespace: str) -> IsolatedNamespaceCounts | None: ...

    def read_dead_letters(self, topic: str) -> tuple[DeadLetter, ...]: ...

    def cleanup(self, *, container_name: str, topic: str, namespace: str) -> None: ...


class LivePoisonDrillBackend:
    """Real Compose + Redpanda + Trino backend for `poison_message.py`."""

    def __init__(
        self,
        *,
        compose: common.ComposeClient,
        warehouse: TrinoWarehouse,
        kafka_bootstrap: str = "127.0.0.1:19092",
    ) -> None:
        self._compose = compose
        self._wh = warehouse
        self._bootstrap = kafka_bootstrap

    def prod_stream_counts(self) -> tuple[int | None, int | None]:
        trades: int | None = None
        quar: int | None = None
        if self._wh.table_exists(SCHEMA_STREAM, STREAM_TRADES_TABLE):
            trades = self._wh.table_count(SCHEMA_STREAM, STREAM_TRADES_TABLE)
        if self._wh.table_exists(SCHEMA_STREAM, STREAM_QUARANTINE_TABLE):
            quar = self._wh.table_count(SCHEMA_STREAM, STREAM_QUARANTINE_TABLE)
        return trades, quar

    def namespace_exists(self, namespace: str) -> bool:
        ns = check_ident(namespace)
        row = self._wh._query_one(
            f"SELECT 1 FROM {CATALOG}.information_schema.schemata "
            f"WHERE schema_name = '{ns}' LIMIT 1"
        )
        return row is not None

    def topic_exists(self, topic: str) -> bool:
        common.validate_isolated_stream_targets(topic, "drill_probe")
        res = self._compose.exec_compose(
            ["exec", "-T", "redpanda", "rpk", "topic", "describe", topic, "--brokers", "redpanda:9092"],
            profiles=STREAM_PROFILES,
            check=False,
        )
        return res.returncode == 0

    def create_topic_and_publish(
        self,
        topic: str,
        payloads: Sequence[tuple[bytes, bytes]],
    ) -> None:
        common.validate_isolated_stream_targets(topic, "drill_probe")
        from confluent_kafka import Producer

        self._compose.exec_compose(
            [
                "exec",
                "-T",
                "redpanda",
                "rpk",
                "topic",
                "create",
                topic,
                dead_letter_name(topic),
                "--brokers",
                "redpanda:9092",
                "--partitions",
                "1",
                "--replicas",
                "1",
            ],
            profiles=STREAM_PROFILES,
            check=True,
        )
        producer = Producer(
            {
                "bootstrap.servers": self._bootstrap,
                "enable.idempotence": True,
                "acks": "all",
            }
        )
        errors: list[str] = []
        for key, value in payloads:
            producer.produce(
                topic,
                key=key,
                value=value,
                on_delivery=lambda err, _msg: errors.append(str(err)) if err is not None else None,
            )
        remaining = producer.flush(15.0)
        if errors or remaining > 0:
            raise RuntimeError(f"failed to publish drill payloads: errors={errors}, remaining={remaining}")

    def start_isolated_sink(self, *, container_name: str, topic: str, namespace: str) -> None:
        common.validate_isolated_stream_targets(topic, namespace)
        self._compose.exec_compose(
            [
                "run",
                "-d",
                "--no-deps",
                "--name",
                container_name,
                "-e",
                f"KAFKA_TOPIC={topic}",
                "-e",
                f"STREAM_NAMESPACE={namespace}",
                "-e",
                f"CHECKPOINT_DIR=/tmp/ckpt_{namespace}",
                "-e",
                f"READY_FILE=/tmp/ready_{namespace}",
                "-e",
                "TRIGGER_SECONDS=5",
                "spark-stream",
            ],
            profiles=STREAM_PROFILES,
            check=True,
        )

    def read_isolated_counts(self, namespace: str) -> IsolatedNamespaceCounts | None:
        ns = check_ident(namespace)
        if not (
            self._wh.table_exists(ns, STREAM_TRADES_TABLE)
            and self._wh.table_exists(ns, STREAM_QUARANTINE_TABLE)
            and self._wh.table_exists(ns, STREAM_BATCHES_TABLE)
        ):
            return None
        valid = self._wh.table_count(ns, STREAM_TRADES_TABLE)
        quar = self._wh.table_count(ns, STREAM_QUARANTINE_TABLE)
        inv_row = self._wh._query_one(
            f"SELECT coalesce(sum(rows_invalid), 0) FROM {CATALOG}.{ns}.{STREAM_BATCHES_TABLE}"
        )
        batch_inv = int(inv_row[0]) if inv_row and inv_row[0] is not None else 0
        reason_rows = self._wh._query_all(
            f"SELECT reason FROM {CATALOG}.{ns}.{STREAM_QUARANTINE_TABLE} ORDER BY kafka_offset"
        )
        reasons = tuple(str(r[0]) for r in reason_rows if r and r[0] is not None)
        return IsolatedNamespaceCounts(
            valid_rows=valid,
            quarantine_rows=quar,
            batch_invalid_rows=batch_inv,
            reasons=reasons,
        )

    def read_dead_letters(self, topic: str) -> tuple[DeadLetter, ...]:
        """Every record of the drill's dead-letter topic, in order."""
        common.validate_isolated_stream_targets(topic, "drill_probe")
        from confluent_kafka import Consumer, TopicPartition

        consumer = Consumer(
            {"bootstrap.servers": self._bootstrap, "group.id": f"{topic}.check", "enable.auto.commit": False}
        )
        found: list[DeadLetter] = []
        try:
            partition = TopicPartition(dead_letter_name(topic), 0, 0)
            _, end = consumer.get_watermark_offsets(partition, timeout=15.0)
            consumer.assign([partition])
            while len(found) < end:
                message = consumer.poll(15.0)
                if message is None or message.error():
                    raise RuntimeError(f"cannot read {dead_letter_name(topic)}: {message and message.error()}")
                headers = {k: v.decode("utf-8") for k, v in message.headers() or []}
                found.append(DeadLetter(int(headers["source_offset"]), headers["reason"], message.value()))
        finally:
            consumer.close()
        return tuple(found)

    def cleanup(self, *, container_name: str, topic: str, namespace: str) -> None:
        common.validate_isolated_stream_targets(topic, namespace)
        ns = check_ident(namespace)
        self._compose.runner.run(["docker", "rm", "-f", container_name], check=False)
        for tbl in (STREAM_TRADES_TABLE, STREAM_QUARANTINE_TABLE, STREAM_BATCHES_TABLE):
            self._wh._execute(f"DROP TABLE IF EXISTS {CATALOG}.{ns}.{tbl}")
        self._wh._execute(f"DROP SCHEMA IF EXISTS {CATALOG}.{ns}")
        self._compose.exec_compose(
            [
                "exec",
                "-T",
                "redpanda",
                "rpk",
                "topic",
                "delete",
                topic,
                dead_letter_name(topic),
                "--brokers",
                "redpanda:9092",
            ],
            profiles=STREAM_PROFILES,
            check=False,
        )


@dataclass(frozen=True)
class _PoisonDrillState:
    topic: str
    namespace: str
    container_name: str
    topic_exists: bool
    namespace_exists: bool
    prod_trades: int | None
    prod_quarantine: int | None


def run_poison_message_drill(
    *,
    yes: bool,
    backend: PoisonDrillBackend,
    topic: str | None = None,
    namespace: str | None = None,
    timeout_s: float = 90.0,
    clock_fn: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    suffix = uuid.uuid4().hex[:8]
    drill_topic = topic if topic is not None else f"drill.poison.{suffix}"
    drill_ns = namespace if namespace is not None else f"drill_poison_{suffix}"
    common.validate_isolated_stream_targets(drill_topic, drill_ns)
    container_name = f"ledgerflow-{drill_ns.replace('_', '-')}"

    def record_before() -> _PoisonDrillState:
        t_exists = backend.topic_exists(drill_topic)
        n_exists = backend.namespace_exists(drill_ns)
        common.expect(not t_exists, f"isolated topic {drill_topic!r} already exists")
        common.expect(not n_exists, f"isolated namespace {drill_ns!r} already exists")
        prod_trades, prod_quar = backend.prod_stream_counts()
        return _PoisonDrillState(
            topic=drill_topic,
            namespace=drill_ns,
            container_name=container_name,
            topic_exists=t_exists,
            namespace_exists=n_exists,
            prod_trades=prod_trades,
            prod_quarantine=prod_quar,
        )

    def inject_and_detect(before: _PoisonDrillState) -> list[str]:
        payloads = build_drill_payloads()
        backend.create_topic_and_publish(before.topic, payloads)
        backend.start_isolated_sink(
            container_name=before.container_name,
            topic=before.topic,
            namespace=before.namespace,
        )

        def _settled() -> IsolatedNamespaceCounts | None:
            counts = backend.read_isolated_counts(before.namespace)
            if counts is not None and (counts.valid_rows + counts.quarantine_rows) >= len(payloads):
                return counts
            return None

        counts = common.wait_until(
            _settled,
            description=f"isolated sink to commit 4 records in {before.namespace}",
            timeout_s=timeout_s,
            interval_s=2.0,
            clock=clock_fn,
            sleep=sleep_fn,
        )
        common.expect(
            counts.valid_rows == 2,
            f"expected 2 valid trades in {before.namespace}.coinbase_trades, got {counts.valid_rows}",
        )
        common.expect(
            counts.quarantine_rows == 2,
            f"expected 2 quarantined rows in {before.namespace}.coinbase_trades_quarantine, "
            f"got {counts.quarantine_rows}",
        )
        common.expect(
            counts.batch_invalid_rows == 2,
            f"expected sink_batches.rows_invalid == 2, got {counts.batch_invalid_rows}",
        )
        common.expect(
            all(r.startswith("missing_or_invalid:") for r in counts.reasons),
            f"unexpected quarantine reasons: {counts.reasons!r}",
        )
        # a repeated batch may publish a record again, so compare each record once, by its source offset
        letters = {d.source_offset: d for d in backend.read_dead_letters(before.topic)}
        common.expect(
            {o: d.value for o, d in letters.items()} == {1: payloads[1][1], 3: payloads[3][1]},
            f"dead-letter topic does not hold exactly the 2 poison payloads unchanged: {letters!r}",
        )
        common.expect(
            tuple(letters[o].reason for o in sorted(letters)) == counts.reasons,
            "dead-letter reasons differ from the quarantine table",
        )
        return [
            f"{before.namespace}.coinbase_trades stored 2/2 valid rows without query crash",
            f"{before.namespace}.coinbase_trades_quarantine captured 2/2 poison rows ({counts.reasons})",
            f"{before.namespace}.sink_batches reconciled rows_invalid=2",
            f"{dead_letter_name(before.topic)} holds the same 2 records byte for byte, with the same reasons",
        ]

    def restore(before: _PoisonDrillState) -> None:
        backend.cleanup(
            container_name=before.container_name,
            topic=before.topic,
            namespace=before.namespace,
        )

    def record_after(before: _PoisonDrillState) -> _PoisonDrillState:
        prod_trades, prod_quar = backend.prod_stream_counts()
        return _PoisonDrillState(
            topic=before.topic,
            namespace=before.namespace,
            container_name=before.container_name,
            topic_exists=backend.topic_exists(before.topic),
            namespace_exists=backend.namespace_exists(before.namespace),
            prod_trades=prod_trades,
            prod_quarantine=prod_quar,
        )

    def verify_restored(before: _PoisonDrillState, after: _PoisonDrillState) -> None:
        common.expect(not after.topic_exists, f"isolated topic {after.topic!r} was not deleted")
        common.expect(not after.namespace_exists, f"isolated namespace {after.namespace!r} was not dropped")
        common.expect(
            after.prod_quarantine == before.prod_quarantine,
            f"real stream.coinbase_trades_quarantine changed ({before.prod_quarantine} -> "
            f"{after.prod_quarantine})",
        )
        if before.prod_trades is not None and after.prod_trades is not None:
            common.expect(
                after.prod_trades >= before.prod_trades,
                f"real stream.coinbase_trades decreased ({after.prod_trades} < {before.prod_trades})",
            )

    def build_rows(before: _PoisonDrillState, after: _PoisonDrillState) -> list[common.TableRow]:
        b_trades = str(before.prod_trades) if before.prod_trades is not None else "absent"
        a_trades = str(after.prod_trades) if after.prod_trades is not None else "absent"
        b_quar = str(before.prod_quarantine) if before.prod_quarantine is not None else "absent"
        a_quar = str(after.prod_quarantine) if after.prod_quarantine is not None else "absent"
        return [
            common.TableRow(
                f"isolated topic ({before.topic})",
                str(before.topic_exists),
                str(after.topic_exists),
            ),
            common.TableRow(
                f"isolated schema ({before.namespace})",
                str(before.namespace_exists),
                str(after.namespace_exists),
            ),
            common.TableRow("real stream.coinbase_trades", b_trades, a_trades),
            common.TableRow("real stream.coinbase_trades_quarantine", b_quar, a_quar),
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
    from ledgerflow.stream import load_stream_settings

    parser = common.build_drill_arg_parser(SPEC)
    parser.add_argument(
        "--topic",
        default=None,
        help="isolated drill topic name (must start with 'drill.'; default: drill.poison.<random>)",
    )
    parser.add_argument(
        "--namespace",
        default=None,
        help="isolated Iceberg STREAM_NAMESPACE (must start with 'drill_'; default: drill_poison_<random>)",
    )
    args = parser.parse_args(argv)
    try:
        preview_topic = args.topic if args.topic is not None else "drill.poison.preview"
        preview_ns = args.namespace if args.namespace is not None else "drill_poison_preview"
        common.validate_isolated_stream_targets(preview_topic, preview_ns)
    except ValueError as exc:
        print(f"usage error: {exc}", file=sys.stderr)
        return 2

    if not args.yes:
        return run_poison_message_drill(
            yes=False,
            backend=None,  # type: ignore[arg-type]
            topic=args.topic,
            namespace=args.namespace,
        )

    env_file: Path = args.env_file
    stream_cfg = load_stream_settings(env_file)
    compose = common.ComposeClient(compose_file=args.compose_file, env_file=env_file)
    warehouse = TrinoWarehouse.from_env(env_file)
    backend = LivePoisonDrillBackend(
        compose=compose,
        warehouse=warehouse,
        kafka_bootstrap=stream_cfg.kafka_bootstrap,
    )
    return run_poison_message_drill(
        yes=True,
        backend=backend,
        topic=args.topic,
        namespace=args.namespace,
    )


if __name__ == "__main__":
    sys.exit(main())
