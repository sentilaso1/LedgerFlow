"""Redpanda topic and Trino Iceberg `stream.*` probes for Prometheus metrics."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ledgerflow.ops.domains import (
    CATALOG,
    SCHEMA_STREAM,
    STREAM_BATCHES_TABLE,
    STREAM_QUARANTINE_TABLE,
    STREAM_TRADES_TABLE,
    check_ident,
)
from ledgerflow.ops.sla import ensure_utc, parse_observed_timestamp
from ledgerflow.ops.store import utcnow
from ledgerflow.ops.warehouse import TrinoWarehouse, Warehouse
from ledgerflow.stream import DEFAULT_KAFKA_TOPIC, DEFAULT_PRODUCTS, load_stream_settings

log = logging.getLogger("ledgerflow.metrics.stream")

DEFAULT_TAIL_MESSAGES = 2000
DEFAULT_KAFKA_TIMEOUT_SECONDS = 3.0


@dataclass(frozen=True)
class SinkProbeResult:
    """State read from `iceberg.stream.*` tables when present."""

    tables_present: bool
    last_trade_ids: dict[str, int] = field(default_factory=dict)
    batch_invalid_rows: int | None = None
    quarantine_rows: int | None = None
    last_batch_age_seconds: float | None = None


@dataclass(frozen=True)
class StreamStateSnapshot:
    """Combined Redpanda and Iceberg stream metrics snapshot."""

    redpanda_up: bool
    trino_up: bool
    topic_last_trade_ids: dict[str, int] = field(default_factory=dict)
    sink_tables_present: bool = False
    sink_last_trade_ids: dict[str, int] = field(default_factory=dict)
    batch_invalid_rows: int | None = None
    quarantine_rows: int | None = None
    last_batch_age_seconds: float | None = None
    redpanda_duration_seconds: float = 0.0
    trino_duration_seconds: float = 0.0


def sink_max_trade_ids_sql(schema: str = SCHEMA_STREAM) -> str:
    """Build SQL returning `(product_id, max(trade_id))` from `coinbase_trades`."""
    s = check_ident(schema)
    return (
        f"SELECT product_id, max(trade_id) "
        f"FROM {CATALOG}.{s}.{STREAM_TRADES_TABLE} "
        "GROUP BY product_id"
    )


def _create_kafka_consumer(bootstrap_servers: str, timeout_seconds: float) -> tuple[Any, Any]:
    from confluent_kafka import Consumer, TopicPartition

    timeout_ms = max(500, int(timeout_seconds * 1000))
    consumer = Consumer(
        {
            "bootstrap.servers": bootstrap_servers,
            "group.id": "ledgerflow-metrics-exporter",
            "enable.auto.commit": False,
            "socket.timeout.ms": timeout_ms,
        }
    )
    return consumer, TopicPartition


def read_topic_last_trade_ids(
    bootstrap_servers: str,
    *,
    topic: str = DEFAULT_KAFKA_TOPIC,
    products: Sequence[str] = DEFAULT_PRODUCTS,
    tail_messages: int = DEFAULT_TAIL_MESSAGES,
    timeout_seconds: float = DEFAULT_KAFKA_TIMEOUT_SECONDS,
    consumer_factory: Callable[[str, float], tuple[Any, Any]] | None = None,
) -> dict[str, int]:
    """Read the highest `trade_id` per configured product from the tail of `topic`.

    Uses direct partition assignment without group subscription or offset commits so
    scraping never triggers consumer rebalances or pollutes Redpanda group metrics.
    """
    if not bootstrap_servers or not bootstrap_servers.strip():
        raise ValueError("bootstrap_servers must not be empty")
    if tail_messages < 1:
        raise ValueError("tail_messages must be >= 1")
    if timeout_seconds <= 0:
        raise ValueError("timeout_seconds must be > 0")

    allowed = frozenset(products)
    if not allowed:
        return {}

    factory = consumer_factory or _create_kafka_consumer
    consumer, tp_cls = factory(bootstrap_servers.strip(), timeout_seconds)
    last_ids: dict[str, int] = {}
    deadline = time.monotonic() + timeout_seconds

    try:
        meta = consumer.list_topics(topic=topic, timeout=timeout_seconds)
        topic_meta = meta.topics.get(topic) if getattr(meta, "topics", None) else None
        if topic_meta is None:
            return {}
        topic_err = getattr(topic_meta, "error", None)
        if topic_err is not None:
            err_text = str(topic_err)
            if "UNKNOWN_TOPIC" in err_text:
                return {}
            raise RuntimeError(f"Redpanda topic {topic!r} error: {err_text}")

        for part_id in sorted(topic_meta.partitions):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            low, high = consumer.get_watermark_offsets(
                tp_cls(topic, part_id),
                timeout=max(0.2, remaining),
            )
            if high <= low:
                continue

            start_offset = max(low, high - tail_messages)
            consumer.assign([tp_cls(topic, part_id, start_offset)])
            while time.monotonic() < deadline:
                wait_s = min(0.25, max(0.05, deadline - time.monotonic()))
                msg = consumer.poll(wait_s)
                if msg is None:
                    continue
                if msg.error() is not None:
                    break
                raw_val = msg.value()
                if raw_val is not None:
                    _record_trade_id(raw_val, allowed, last_ids)
                if int(msg.offset()) >= high - 1:
                    break
    finally:
        consumer.close()

    return last_ids


def _record_trade_id(
    raw_val: bytes | str,
    allowed: frozenset[str],
    out: dict[str, int],
) -> None:
    try:
        text = raw_val.decode("utf-8") if isinstance(raw_val, bytes) else raw_val
        payload = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError, TypeError):
        return
    if not isinstance(payload, dict):
        return
    product_id = payload.get("product_id")
    trade_id = payload.get("trade_id")
    if (
        isinstance(product_id, str)
        and product_id in allowed
        and isinstance(trade_id, int)
        and not isinstance(trade_id, bool)
        and trade_id > 0
    ):
        prev = out.get(product_id)
        if prev is None or trade_id > prev:
            out[product_id] = trade_id


def _query_sink_trade_ids(warehouse: Warehouse, allowed: frozenset[str]) -> dict[str, int]:
    custom_fn = getattr(warehouse, "stream_max_trade_ids", None)
    if callable(custom_fn):
        raw_map = custom_fn()
        return {
            str(k): int(v)
            for k, v in raw_map.items()
            if str(k) in allowed and v is not None and int(v) > 0
        }

    query_all = getattr(warehouse, "_query_all", None)
    if callable(query_all):
        rows = query_all(sink_max_trade_ids_sql(SCHEMA_STREAM))
        result: dict[str, int] = {}
        for row in rows:
            if len(row) >= 2 and row[0] in allowed and row[1] is not None:
                val = int(row[1])
                if val > 0:
                    result[str(row[0])] = val
        return result

    return {}


def read_sink_stream_state(
    warehouse: Warehouse,
    *,
    products: Sequence[str] = DEFAULT_PRODUCTS,
    now: datetime | None = None,
) -> SinkProbeResult:
    """Query `iceberg.stream.*` via `warehouse` when the streaming tables exist."""
    allowed = frozenset(products)
    trades_exist = warehouse.table_exists(SCHEMA_STREAM, STREAM_TRADES_TABLE)
    batches_exist = warehouse.table_exists(SCHEMA_STREAM, STREAM_BATCHES_TABLE)
    quarantine_exist = warehouse.table_exists(SCHEMA_STREAM, STREAM_QUARANTINE_TABLE)

    if not (trades_exist or batches_exist or quarantine_exist):
        return SinkProbeResult(tables_present=False)

    last_trade_ids = _query_sink_trade_ids(warehouse, allowed) if trades_exist else {}

    batch_invalid: int | None = None
    quarantine_rows: int | None = None
    if batches_exist and quarantine_exist:
        batch_invalid, quarantine_rows = warehouse.crypto_invalid_counts()
    elif quarantine_exist:
        quarantine_rows = warehouse.table_count(SCHEMA_STREAM, STREAM_QUARANTINE_TABLE)

    last_batch_age: float | None = None
    if batches_exist:
        raw_committed = warehouse.max_value(SCHEMA_STREAM, STREAM_BATCHES_TABLE, "committed_at")
        committed_at = parse_observed_timestamp(raw_committed)
        if committed_at is not None:
            ref_now = ensure_utc(now or utcnow())
            last_batch_age = max(0.0, (ref_now - committed_at).total_seconds())

    return SinkProbeResult(
        tables_present=True,
        last_trade_ids=last_trade_ids,
        batch_invalid_rows=batch_invalid,
        quarantine_rows=quarantine_rows,
        last_batch_age_seconds=last_batch_age,
    )


class StreamMetricsProber:
    """Probes Redpanda and Trino `stream.*` tables independently so partial outages degrade cleanly."""

    def __init__(
        self,
        *,
        warehouse_factory: Callable[[], Warehouse] | None = None,
        bootstrap_servers: str | None = None,
        topic: str = DEFAULT_KAFKA_TOPIC,
        products: Sequence[str] = DEFAULT_PRODUCTS,
        topic_reader: Callable[..., dict[str, int]] = read_topic_last_trade_ids,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._warehouse_factory = warehouse_factory or TrinoWarehouse.from_env
        self._bootstrap_servers = bootstrap_servers
        self._topic = topic
        self.products = tuple(products)
        self._topic_reader = topic_reader
        self._clock = clock

    @classmethod
    def from_env(cls, env_file: Path = Path(".env")) -> StreamMetricsProber:
        settings = load_stream_settings(env_file)
        return cls(
            warehouse_factory=lambda: TrinoWarehouse.from_env(env_file),
            bootstrap_servers=settings.kafka_bootstrap,
            topic=settings.kafka_topic,
            products=settings.products,
        )

    def probe(self, *, now: datetime | None = None) -> StreamStateSnapshot:
        redpanda_up = False
        topic_ids: dict[str, int] = {}
        t0 = self._clock()
        if self._bootstrap_servers and self._bootstrap_servers.strip():
            try:
                topic_ids = self._topic_reader(
                    self._bootstrap_servers,
                    topic=self._topic,
                    products=self.products,
                )
                redpanda_up = True
            except Exception as exc:
                log.warning("Redpanda metrics probe failed: %s", exc)
        redpanda_elapsed = max(0.0, self._clock() - t0)

        trino_up = False
        sink_res = SinkProbeResult(tables_present=False)
        t1 = self._clock()
        try:
            warehouse = self._warehouse_factory()
            sink_res = read_sink_stream_state(warehouse, products=self.products, now=now)
            trino_up = True
        except Exception as exc:
            log.warning("Trino stream metrics probe failed: %s", exc)
        trino_elapsed = max(0.0, self._clock() - t1)

        sink_ids = dict(sink_res.last_trade_ids)
        if sink_res.tables_present:
            for prod in topic_ids:
                if prod in self.products:
                    sink_ids.setdefault(prod, 0)

        return StreamStateSnapshot(
            redpanda_up=redpanda_up,
            trino_up=trino_up,
            topic_last_trade_ids=topic_ids,
            sink_tables_present=sink_res.tables_present,
            sink_last_trade_ids=sink_ids,
            batch_invalid_rows=sink_res.batch_invalid_rows,
            quarantine_rows=sink_res.quarantine_rows,
            last_batch_age_seconds=sink_res.last_batch_age_seconds,
            redpanda_duration_seconds=redpanda_elapsed,
            trino_duration_seconds=trino_elapsed,
        )
