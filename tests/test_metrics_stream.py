"""Unit tests with fakes for `ledgerflow.metrics.stream`."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

from ledgerflow.metrics.stream import (
    StreamMetricsProber,
    read_sink_stream_state,
    read_topic_last_trade_ids,
    sink_max_trade_ids_sql,
)

NOW = datetime(2026, 12, 29, 16, 0, 0, tzinfo=timezone.utc)


@dataclass
class _FakeTopicPartition:
    topic: str
    partition: int
    offset: int = -1


@dataclass
class _FakeMessage:
    _offset: int
    _value: bytes | None
    _error: Any = None

    def offset(self) -> int:
        return self._offset

    def value(self) -> bytes | None:
        return self._value

    def error(self) -> Any:
        return self._error


@dataclass
class _FakeTopicMeta:
    partitions: dict[int, Any]
    error: str | None = None


@dataclass
class _FakeClusterMeta:
    topics: dict[str, _FakeTopicMeta]


class _FakeKafkaConsumer:
    def __init__(
        self,
        topic: str,
        partition_messages: dict[int, list[_FakeMessage]],
        *,
        topic_error: str | None = None,
    ) -> None:
        self._topic = topic
        self._partitions = partition_messages
        self._topic_error = topic_error
        self._queue: list[_FakeMessage] = []
        self.closed = False

    def list_topics(self, topic: str | None = None, timeout: float = 3.0) -> _FakeClusterMeta:
        del timeout
        target = topic or self._topic
        if target != self._topic:
            return _FakeClusterMeta(topics={})
        meta = _FakeTopicMeta(
            partitions={p: object() for p in self._partitions},
            error=self._topic_error,
        )
        return _FakeClusterMeta(topics={self._topic: meta})

    def get_watermark_offsets(
        self,
        tp: _FakeTopicPartition,
        timeout: float = 3.0,
    ) -> tuple[int, int]:
        del timeout
        msgs = self._partitions.get(tp.partition, [])
        if not msgs:
            return (0, 0)
        return (msgs[0].offset(), msgs[-1].offset() + 1)

    def assign(self, partitions: list[_FakeTopicPartition]) -> None:
        tp = partitions[0]
        self._queue = [
            m for m in self._partitions.get(tp.partition, []) if m.offset() >= tp.offset
        ]

    def poll(self, timeout: float = 0.2) -> _FakeMessage | None:
        del timeout
        return self._queue.pop(0) if self._queue else None

    def close(self) -> None:
        self.closed = True


class _FakeStreamWarehouse:
    def __init__(
        self,
        *,
        existing_tables: set[str] | None = None,
        trade_ids: dict[str, int] | None = None,
        invalid_counts: tuple[int, int] = (0, 0),
        last_committed_at: datetime | None = None,
        fail: bool = False,
    ) -> None:
        self.existing_tables = existing_tables if existing_tables is not None else set()
        self.trade_ids = dict(trade_ids or {})
        self.invalid_counts = invalid_counts
        self.last_committed_at = last_committed_at
        self.fail = fail

    def table_exists(self, schema: str, table: str) -> bool:
        if self.fail:
            raise RuntimeError("Iceberg REST catalog unreachable")
        return f"{schema}.{table}" in self.existing_tables

    def stream_max_trade_ids(self) -> dict[str, int]:
        return dict(self.trade_ids)

    def crypto_invalid_counts(self) -> tuple[int, int]:
        return self.invalid_counts

    def max_value(self, schema: str, table: str, column: str) -> Any:
        del schema, table, column
        return self.last_committed_at

    def table_count(self, schema: str, table: str) -> int:
        del schema, table
        return self.invalid_counts[1]


def test_read_topic_last_trade_ids_handles_shared_partition_and_poison_records() -> None:
    # Both BTC-USD and ETH-USD share partition 0 while partition 1 is empty, and a corrupt JSON
    # message plus an unconfigured product appear in the tail.
    p0 = [
        _FakeMessage(0, json.dumps({"product_id": "ETH-USD", "trade_id": 450}).encode("utf-8")),
        _FakeMessage(1, b"{poison-not-json"),
        _FakeMessage(2, json.dumps({"product_id": "BTC-USD", "trade_id": 905}).encode("utf-8")),
        _FakeMessage(3, json.dumps({"product_id": "BTC-USD", "trade_id": 902}).encode("utf-8")),
        _FakeMessage(4, json.dumps({"product_id": "SOL-USD", "trade_id": 9999}).encode("utf-8")),
    ]
    fake_consumer = _FakeKafkaConsumer("coinbase.matches", {0: p0, 1: []})

    result = read_topic_last_trade_ids(
        "redpanda:9092",
        topic="coinbase.matches",
        products=("BTC-USD", "ETH-USD"),
        tail_messages=10,
        consumer_factory=lambda _bs, _to: (fake_consumer, _FakeTopicPartition),
    )

    assert fake_consumer.closed is True
    assert result == {"BTC-USD": 905, "ETH-USD": 450}


def test_read_topic_last_trade_ids_handles_unknown_topic_and_validation() -> None:
    missing_topic = _FakeKafkaConsumer(
        "coinbase.matches",
        {},
        topic_error="KafkaError{code=UNKNOWN_TOPIC_OR_PART}",
    )
    assert (
        read_topic_last_trade_ids(
            "redpanda:9092",
            consumer_factory=lambda _bs, _to: (missing_topic, _FakeTopicPartition),
        )
        == {}
    )
    assert missing_topic.closed is True

    with pytest.raises(ValueError, match="bootstrap_servers"):
        read_topic_last_trade_ids("   ")
    with pytest.raises(ValueError, match="tail_messages"):
        read_topic_last_trade_ids("redpanda:9092", tail_messages=0)


def test_read_sink_stream_state_and_prober_partial_availability() -> None:
    assert "coinbase_trades" in sink_max_trade_ids_sql("stream")

    # 1. Core stack running without `stream.*` tables yet: trino_up=True, tables_present=False.
    empty_wh = _FakeStreamWarehouse(existing_tables=set())
    empty_res = read_sink_stream_state(empty_wh, now=NOW)  # type: ignore[arg-type]
    assert empty_res.tables_present is False

    # 2. Streaming tables present; ETH-USD is in Redpanda topic but not yet committed to Iceberg sink.
    active_wh = _FakeStreamWarehouse(
        existing_tables={
            "stream.coinbase_trades",
            "stream.sink_batches",
            "stream.coinbase_trades_quarantine",
        },
        trade_ids={"BTC-USD": 900, "UNBOUNDED-USD": 123},
        invalid_counts=(3, 3),
        last_committed_at=NOW - timedelta(seconds=22),
    )
    prober = StreamMetricsProber(
        warehouse_factory=lambda: active_wh,  # type: ignore[return-value]
        bootstrap_servers="redpanda:9092",
        products=("BTC-USD", "ETH-USD"),
        topic_reader=lambda *_a, **_kw: {"BTC-USD": 910, "ETH-USD": 50},
    )
    snap = prober.probe(now=NOW)
    assert snap.redpanda_up is True
    assert snap.trino_up is True
    assert snap.sink_tables_present is True
    assert snap.topic_last_trade_ids == {"BTC-USD": 910, "ETH-USD": 50}
    # ETH-USD gets sink default 0 so (topic - sink) lag evaluates to 50 immediately.
    assert snap.sink_last_trade_ids == {"BTC-USD": 900, "ETH-USD": 0}
    assert snap.batch_invalid_rows == 3
    assert snap.quarantine_rows == 3
    assert snap.last_batch_age_seconds == pytest.approx(22.0)

    # 3. Redpanda down while Trino stays up -> degrades cleanly without raising.
    def _failing_topic(*_a: Any, **_kw: Any) -> dict[str, int]:
        raise RuntimeError("broker down")

    degraded = StreamMetricsProber(
        warehouse_factory=lambda: active_wh,  # type: ignore[return-value]
        bootstrap_servers="redpanda:9092",
        topic_reader=_failing_topic,
    ).probe(now=NOW)
    assert degraded.redpanda_up is False
    assert degraded.trino_up is True
    assert degraded.sink_last_trade_ids == {"BTC-USD": 900}
