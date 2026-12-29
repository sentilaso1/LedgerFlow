"""Integration tests for idempotent Kafka produce, keyed ordering, and offsets on Redpanda v25.3.1."""

from __future__ import annotations

import contextlib
import json
import socket
import time
import uuid
from collections.abc import Iterator
from typing import Any

import pytest

from ledgerflow.metrics.stream import read_topic_last_trade_ids
from ledgerflow.stream.producer import KafkaPublisher, kafka_producer_config

pytestmark = pytest.mark.integration

REDPANDA_IMAGE = "redpandadata/redpanda:v25.3.1"


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for_redpanda(bootstrap: str, admin_cls: Any, timeout_s: float = 60.0) -> None:
    admin = admin_cls({"bootstrap.servers": bootstrap})
    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            admin.list_topics(timeout=2.0)
            return
        except Exception as exc:
            last_err = exc
            time.sleep(0.5)
    raise RuntimeError(f"Redpanda did not become ready at {bootstrap} within {timeout_s}s: {last_err}")


def _make_trade(product_id: str, trade_id: int) -> dict[str, Any]:
    return {
        "trade_id": trade_id,
        "product_id": product_id,
        "price": "97450.12500000",
        "size": "0.01500000",
        "side": "buy",
        "time": "2026-12-29T12:00:00.123456Z",
        "sequence": 900_000 + trade_id,
        "maker_order_id": None,
        "taker_order_id": None,
        "_source": "ws",
        "_received_at": "2026-12-29T12:00:00.200000Z",
    }


def _create_topic(bootstrap: str, topic: str, partitions: int) -> None:
    from confluent_kafka.admin import AdminClient, NewTopic

    admin = AdminClient({"bootstrap.servers": bootstrap})
    futures = admin.create_topics([NewTopic(topic, num_partitions=partitions, replication_factor=1)])
    for fut in futures.values():
        fut.result(timeout=15.0)


@pytest.fixture(scope="module")
def redpanda_bootstrap() -> Iterator[str]:
    pytest.importorskip("testcontainers")
    pytest.importorskip("confluent_kafka")
    from confluent_kafka.admin import AdminClient
    from testcontainers.core.container import DockerContainer

    host_port = _pick_free_port()
    bootstrap = f"127.0.0.1:{host_port}"
    container = (
        DockerContainer(REDPANDA_IMAGE)
        .with_command(
            [
                "redpanda",
                "start",
                "--mode=dev-container",
                "--smp=1",
                "--memory=512M",
                "--reserve-memory=0M",
                "--node-id=0",
                "--check=false",
                "--kafka-addr=0.0.0.0:19092",
                f"--advertise-kafka-addr={bootstrap}",
            ]
        )
        .with_bind_ports(19092, host_port)
    )

    try:
        container.start()
    except Exception as exc:
        with contextlib.suppress(Exception):
            container.stop()
        pytest.skip(f"Docker unavailable for {REDPANDA_IMAGE} testcontainer: {exc}")

    try:
        _wait_for_redpanda(bootstrap, AdminClient)
        yield bootstrap
    finally:
        with contextlib.suppress(Exception):
            container.stop()


def test_idempotent_produce_and_acked_watermarks(redpanda_bootstrap: str) -> None:
    from confluent_kafka import OFFSET_BEGINNING, Consumer, TopicPartition

    cfg = kafka_producer_config(redpanda_bootstrap)
    assert cfg["enable.idempotence"] is True
    assert cfg["acks"] == "all"

    topic = f"test.idempotent.{uuid.uuid4().hex[:8]}"
    _create_topic(redpanda_bootstrap, topic, partitions=1)

    publisher = KafkaPublisher(redpanda_bootstrap, topic=topic)
    for tid in range(1, 11):
        publisher.publish(_make_trade("BTC-USD", tid))
    assert publisher.flush(15.0) == 0
    assert publisher.delivery_errors == 0
    assert publisher.delivered_count == 10
    assert publisher.acked_trade_ids() == {"BTC-USD": 10}

    consumer = Consumer(
        {
            "bootstrap.servers": redpanda_bootstrap,
            "group.id": f"verify-{uuid.uuid4().hex[:8]}",
            "enable.auto.commit": False,
        }
    )
    try:
        consumer.assign([TopicPartition(topic, 0, OFFSET_BEGINNING)])
        records: list[dict[str, Any]] = []
        deadline = time.monotonic() + 10.0
        while len(records) < 10 and time.monotonic() < deadline:
            msg = consumer.poll(0.5)
            if msg is not None and msg.error() is None:
                records.append(json.loads(msg.value().decode("utf-8")))
        assert [r["trade_id"] for r in records] == list(range(1, 11))
        assert all(r["price"] == "97450.12500000" for r in records)
    finally:
        consumer.close()


def test_keyed_ordering_and_offsets_across_partitions(redpanda_bootstrap: str) -> None:
    from confluent_kafka import OFFSET_BEGINNING, Consumer, TopicPartition

    topic = f"test.ordering.{uuid.uuid4().hex[:8]}"
    _create_topic(redpanda_bootstrap, topic, partitions=2)

    publisher = KafkaPublisher(redpanda_bootstrap, topic=topic)
    btc_ids = list(range(101, 116))
    eth_ids = list(range(501, 513))
    for idx in range(max(len(btc_ids), len(eth_ids))):
        if idx < len(btc_ids):
            publisher.publish(_make_trade("BTC-USD", btc_ids[idx]))
        if idx < len(eth_ids):
            publisher.publish(_make_trade("ETH-USD", eth_ids[idx]))
    assert publisher.flush(15.0) == 0
    assert publisher.acked_trade_ids() == {"BTC-USD": 115, "ETH-USD": 512}

    total_expected = len(btc_ids) + len(eth_ids)
    consumer = Consumer(
        {
            "bootstrap.servers": redpanda_bootstrap,
            "group.id": f"verify-{uuid.uuid4().hex[:8]}",
            "enable.auto.commit": False,
        }
    )
    try:
        watermarks: dict[int, tuple[int, int]] = {}
        for pid in (0, 1):
            watermarks[pid] = consumer.get_watermark_offsets(TopicPartition(topic, pid), timeout=5.0)
        assert all(lo == 0 for lo, _ in watermarks.values())
        assert sum(hi for _, hi in watermarks.values()) == total_expected

        by_product_partitions: dict[str, set[int]] = {"BTC-USD": set(), "ETH-USD": set()}
        by_product_ids: dict[str, list[int]] = {"BTC-USD": [], "ETH-USD": []}
        offsets_by_partition: dict[int, list[int]] = {0: [], 1: []}

        for pid, (lo, hi) in watermarks.items():
            if hi <= lo:
                continue
            consumer.assign([TopicPartition(topic, pid, OFFSET_BEGINNING)])
            deadline = time.monotonic() + 10.0
            while len(offsets_by_partition[pid]) < (hi - lo) and time.monotonic() < deadline:
                msg = consumer.poll(0.5)
                if msg is None or msg.error() is not None:
                    continue
                key = msg.key().decode("utf-8")
                doc = json.loads(msg.value().decode("utf-8"))
                product = doc["product_id"]
                assert key == product
                by_product_partitions[product].add(msg.partition())
                by_product_ids[product].append(int(doc["trade_id"]))
                offsets_by_partition[pid].append(int(msg.offset()))

        # Each product key hashes consistently to a single partition and preserves strict order.
        assert len(by_product_partitions["BTC-USD"]) == 1
        assert len(by_product_partitions["ETH-USD"]) == 1
        assert by_product_ids["BTC-USD"] == btc_ids
        assert by_product_ids["ETH-USD"] == eth_ids

        # Partition offsets are contiguous 0..high-1.
        for pid, (_lo, hi) in watermarks.items():
            assert offsets_by_partition[pid] == list(range(hi))
    finally:
        consumer.close()

    # Metrics tail reader discovers the exact latest trade_id per product even if partitions are shared.
    tail_ids = read_topic_last_trade_ids(
        redpanda_bootstrap,
        topic=topic,
        products=("BTC-USD", "ETH-USD"),
    )
    assert tail_ids == {"BTC-USD": 115, "ETH-USD": 512}
