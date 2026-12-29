import asyncio
import contextlib
import io
import json
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from ledgerflow.stream.coinbase import (
    CoinbaseStreamClient,
    GapTracker,
    load_state,
    make_rest_client,
    save_state,
)
from ledgerflow.stream.producer import (
    DryRunPublisher,
    KafkaPublisher,
    ProducerRunner,
    build_arg_parser,
    kafka_producer_config,
    serialize_trade_message,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "coinbase"


class _FakeHttpResponse:
    def __init__(self, body: bytes):
        self._buf = io.BytesIO(body)
        self.headers = Message()

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *_: Any) -> None:
        return None


class _FakeKafkaProducer:
    """In-memory mock matching `confluent_kafka.Producer`'s async callback contract."""

    def __init__(self, *, fail_trade_ids: set[int] | None = None, buffer_error_once: bool = False):
        self.fail_trade_ids = fail_trade_ids or set()
        self.buffer_error_once = buffer_error_once
        self.produced: list[tuple[str, bytes, bytes]] = []
        self._callbacks: list[tuple[Any, int]] = []
        self.flush_calls = 0

    def produce(
        self,
        topic: str,
        *,
        key: bytes,
        value: bytes,
        on_delivery: Any,
    ) -> None:
        if self.buffer_error_once:
            self.buffer_error_once = False
            raise BufferError("Local: Queue full")
        doc = json.loads(value.decode("utf-8"))
        self.produced.append((topic, key, value))
        self._callbacks.append((on_delivery, int(doc["trade_id"])))

    def poll(self, timeout: float = 0.0) -> int:
        del timeout
        # Leave callbacks queued until explicit drain/flush when testing deferred acks.
        return 0

    def deliver_pending(self) -> int:
        pending = list(self._callbacks)
        self._callbacks.clear()
        for cb, tid in pending:
            err = f"delivery error on {tid}" if tid in self.fail_trade_ids else None
            cb(err, None)
        return len(pending)

    def flush(self, timeout: float = 30.0) -> int:
        del timeout
        self.flush_calls += 1
        self.deliver_pending()
        return 0


def _sample_record(product_id: str, trade_id: int, source: str = "ws") -> dict[str, Any]:
    return {
        "trade_id": trade_id,
        "product_id": product_id,
        "price": "43825.50",
        "size": "0.02500000",
        "side": "sell",
        "time": "2024-02-07T14:22:11.512004Z",
        "sequence": 73294810312 if source == "ws" else None,
        "maker_order_id": "91c3e804-6421-4d09-8312-5f70a1b4c229" if source == "ws" else None,
        "taker_order_id": "1e84b310-772a-4c95-a640-3d92f018e517" if source == "ws" else None,
        "_source": source,
        "_received_at": "2026-12-22T16:00:00.000000Z",
    }


def test_kafka_producer_config_and_serialization():
    cfg = kafka_producer_config("redpanda:9092")
    assert cfg["bootstrap.servers"] == "redpanda:9092"
    assert cfg["enable.idempotence"] is True
    assert cfg["acks"] == "all"

    rec = _sample_record("BTC-USD", 101, source="rest")
    key, value = serialize_trade_message(rec)
    assert key == b"BTC-USD"
    decoded = json.loads(value.decode("utf-8"))
    assert decoded["price"] == "43825.50"
    assert decoded["size"] == "0.02500000"
    assert decoded["sequence"] is None
    assert decoded["_source"] == "rest"


def test_kafka_publisher_updates_acked_state_only_after_successful_delivery():
    fake = _FakeKafkaProducer(buffer_error_once=True)
    pub = KafkaPublisher("localhost:19092", producer=fake, initial_acked={"BTC-USD": 100})

    pub.publish(_sample_record("BTC-USD", 101))
    pub.publish(_sample_record("BTC-USD", 102))

    # Not yet delivered: watermark must remain at initial 100.
    assert pub.published_count == 2
    assert pub.delivered_count == 0
    assert pub.acked_trade_ids() == {"BTC-USD": 100}
    assert pub.state_dirty is False

    assert pub.flush() == 0
    assert pub.delivered_count == 2
    assert pub.delivery_errors == 0
    assert pub.acked_trade_ids() == {"BTC-USD": 102}
    assert pub.state_dirty is True


def test_kafka_publisher_counts_delivery_errors_and_halts_failed_product_watermark():
    fake = _FakeKafkaProducer(fail_trade_ids={102})
    pub = KafkaPublisher("localhost:19092", producer=fake)

    pub.publish(_sample_record("BTC-USD", 101))
    pub.publish(_sample_record("BTC-USD", 102))
    pub.publish(_sample_record("BTC-USD", 103))
    pub.publish(_sample_record("ETH-USD", 501))

    pub.flush()
    assert pub.delivery_errors == 1
    assert pub.delivered_count == 3
    # BTC-USD failed at 102, so its persisted watermark stops at 101; ETH-USD advances to 501.
    assert pub.acked_trade_ids() == {"BTC-USD": 101, "ETH-USD": 501}


def test_producer_runner_restart_backfills_from_state_and_flushes_on_stop(tmp_path: Path):
    state_file = tmp_path / "stream" / "producer_state.json"
    # Simulate restart where trade 594820102 was the last trade delivered before downtime.
    save_state(state_file, {"BTC-USD": 594820102})

    ws_lines = [
        line
        for line in (FIXTURES_DIR / "ws_matches.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    # Reconnect receives subscriptions + match 594820106 (missing 103..105).
    reconnect_frames = [ws_lines[0], ws_lines[5]]
    rest_body = (FIXTURES_DIR / "rest_trades.json").read_bytes()
    stop = asyncio.Event()

    class _Ws:
        async def send(self, _payload: str) -> None:
            return None

        async def recv(self) -> str:
            if reconnect_frames:
                return reconnect_frames.pop(0)
            await asyncio.sleep(3600)
            return ""

    @contextlib.asynccontextmanager
    async def fake_ws_connect(_url: str):
        yield _Ws()

    rest_client = make_rest_client(
        min_interval=0.0,
        opener=lambda _req, timeout=30.0: _FakeHttpResponse(rest_body),
        sleep=lambda _: None,
    )
    loaded = load_state(state_file)
    stream_client = CoinbaseStreamClient(
        ("BTC-USD",),
        gap_tracker=GapTracker(loaded, max_backfill_trades=1000),
        rest_client=rest_client,
        ws_connect=fake_ws_connect,
    )
    out = io.StringIO()
    dry_pub = DryRunPublisher(stream=out, initial_acked=loaded)

    runner = ProducerRunner(
        ("BTC-USD",),
        state_file=state_file,
        publisher=dry_pub,
        stream_client=stream_client,
        run_seconds=0.15,
        state_save_interval=0.0,
    )
    exit_code = asyncio.run(runner.run_async(stop_event=stop, install_signals=False))
    assert exit_code == 0

    lines = [json.loads(line) for line in out.getvalue().splitlines() if line.strip()]
    assert [(r["trade_id"], r["_source"]) for r in lines] == [
        (594820103, "rest"),
        (594820104, "rest"),
        (594820105, "rest"),
        (594820106, "ws"),
    ]
    assert load_state(state_file) == {"BTC-USD": 594820106}


def test_cli_arg_parser_supports_all_required_flags(tmp_path: Path):
    parser = build_arg_parser()
    state_path = tmp_path / "state.json"
    args = parser.parse_args(
        [
            "--products",
            "BTC-USD,ETH-USD",
            "--bootstrap",
            "redpanda:9092",
            "--state-file",
            str(state_path),
            "--max-backfill-trades",
            "5000",
            "--run-seconds",
            "2.5",
            "--dry-run",
        ]
    )
    assert args.products == "BTC-USD,ETH-USD"
    assert args.bootstrap == "redpanda:9092"
    assert args.state_file == state_path
    assert args.max_backfill_trades == 5000
    assert args.run_seconds == pytest.approx(2.5)
    assert args.dry_run is True
