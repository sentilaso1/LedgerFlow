"""Kafka (Redpanda) producer and CLI (`python -m ledgerflow.stream.producer`) for Coinbase trades."""

import argparse
import asyncio
import contextlib
import json
import logging
import signal
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any, Protocol, TextIO

from ledgerflow.stream import (
    DEFAULT_KAFKA_TOPIC,
    load_stream_settings,
    parse_products,
)
from ledgerflow.stream.coinbase import (
    COINBASE_REST_BASE_URL,
    COINBASE_WS_URL,
    CoinbaseStreamClient,
    CoinbaseStreamError,
    GapTracker,
    StreamStats,
    load_state,
    make_rest_client,
    save_state,
)

log = logging.getLogger("ledgerflow.stream.producer")

DEFAULT_CLIENT_ID = "ledgerflow-coinbase-producer"
DEFAULT_STATS_INTERVAL_SECONDS = 60.0
DEFAULT_STATE_SAVE_INTERVAL_SECONDS = 1.0
DEFAULT_FLUSH_TIMEOUT_SECONDS = 30.0


def kafka_producer_config(
    bootstrap_servers: str,
    *,
    client_id: str = DEFAULT_CLIENT_ID,
) -> dict[str, Any]:
    """Build idempotent `confluent-kafka` Producer settings (`enable.idempotence=true`, `acks=all`)."""
    if not bootstrap_servers or not bootstrap_servers.strip():
        raise ValueError("bootstrap_servers must not be empty")
    return {
        "bootstrap.servers": bootstrap_servers.strip(),
        "client.id": client_id,
        "enable.idempotence": True,
        "acks": "all",
    }


def serialize_trade_message(record: Mapping[str, Any]) -> tuple[bytes, bytes]:
    """Encode `(key, value)` bytes per the `coinbase.matches` Kafka contract."""
    product_id = record.get("product_id")
    if not isinstance(product_id, str) or not product_id.strip():
        raise ValueError(f"record missing valid product_id: {record!r}")
    key = product_id.encode("utf-8")
    value = json.dumps(record, separators=(",", ":")).encode("utf-8")
    return key, value


class TradePublisher(Protocol):
    published_count: int
    delivered_count: int
    delivery_errors: int

    @property
    def state_dirty(self) -> bool: ...

    def publish(self, record: Mapping[str, Any]) -> None: ...

    def poll(self, timeout: float = 0.0) -> int: ...

    def flush(self, timeout: float = DEFAULT_FLUSH_TIMEOUT_SECONDS) -> int: ...

    def acked_trade_ids(self) -> dict[str, int]: ...

    def mark_state_saved(self) -> None: ...


class KafkaPublisher:
    """Idempotent `confluent-kafka` publisher tracking contiguous delivered `trade_id`s per product."""

    def __init__(
        self,
        bootstrap_servers: str,
        *,
        topic: str = DEFAULT_KAFKA_TOPIC,
        producer: Any = None,
        client_id: str = DEFAULT_CLIENT_ID,
        initial_acked: Mapping[str, int] | None = None,
    ):
        if not topic or not topic.strip():
            raise ValueError("Kafka topic must not be empty")
        self.topic = topic.strip()
        self.config = kafka_producer_config(bootstrap_servers, client_id=client_id)
        self._producer = producer if producer is not None else self._create_producer(self.config)
        self.published_count = 0
        self.delivered_count = 0
        self.delivery_errors = 0
        self._acked_trade_ids: dict[str, int] = dict(initial_acked or {})
        self._in_flight: dict[str, deque[list[Any]]] = {}
        self._halted_products: set[str] = set()
        self._state_dirty = False

    @staticmethod
    def _create_producer(config: dict[str, Any]) -> Any:
        try:
            from confluent_kafka import Producer
        except ImportError as exc:
            raise CoinbaseStreamError(
                "confluent-kafka is required to publish to Kafka; "
                "install with `pip install -e '.[stream]'` or pass `--dry-run`"
            ) from exc
        return Producer(config)

    @property
    def state_dirty(self) -> bool:
        return self._state_dirty

    def mark_state_saved(self) -> None:
        self._state_dirty = False

    def acked_trade_ids(self) -> dict[str, int]:
        return dict(self._acked_trade_ids)

    def publish(self, record: Mapping[str, Any]) -> None:
        key, value = serialize_trade_message(record)
        product_id = str(record["product_id"])
        trade_id = int(record["trade_id"])

        queue = self._in_flight.setdefault(product_id, deque())
        track_slot = product_id not in self._halted_products
        slot: list[Any] = [trade_id, False, False]

        def _on_delivery(err: Any, _msg: Any) -> None:
            if err is not None:
                self.delivery_errors += 1
                log.error(
                    "Kafka delivery failed topic=%s product=%s trade_id=%d: %s",
                    self.topic,
                    product_id,
                    trade_id,
                    err,
                )
                if track_slot:
                    slot[1] = True
                    slot[2] = False
                    self._drain_product_queue(product_id)
                return

            self.delivered_count += 1
            if track_slot:
                slot[1] = True
                slot[2] = True
                self._drain_product_queue(product_id)

        while True:
            if track_slot:
                queue.append(slot)
            try:
                self._producer.produce(
                    self.topic,
                    key=key,
                    value=value,
                    on_delivery=_on_delivery,
                )
                break
            except BufferError:
                if track_slot and queue and queue[-1] is slot:
                    queue.pop()
                self._producer.poll(0.5)
            except BaseException:
                if track_slot and queue and queue[-1] is slot:
                    queue.pop()
                raise

        self.published_count += 1
        self._producer.poll(0)

    def _drain_product_queue(self, product_id: str) -> None:
        if product_id in self._halted_products:
            self._in_flight.get(product_id, deque()).clear()
            return
        queue = self._in_flight.get(product_id)
        if not queue:
            return
        while queue and queue[0][1]:
            tid, _, ok = queue[0]
            if not ok:
                # Never advance the persisted watermark past an undelivered trade_id.
                self._halted_products.add(product_id)
                queue.clear()
                return
            queue.popleft()
            prev = self._acked_trade_ids.get(product_id)
            if prev is None or tid > prev:
                self._acked_trade_ids[product_id] = tid
                self._state_dirty = True

    def poll(self, timeout: float = 0.0) -> int:
        return int(self._producer.poll(timeout))

    def flush(self, timeout: float = DEFAULT_FLUSH_TIMEOUT_SECONDS) -> int:
        remaining = int(self._producer.flush(timeout))
        if remaining > 0:
            log.warning(
                "%d Kafka message(s) remained buffered after %.1fs flush",
                remaining,
                timeout,
            )
        return remaining


class DryRunPublisher:
    """Line-delimited JSON publisher for `--dry-run` (prints to stdout instead of Kafka)."""

    def __init__(
        self,
        *,
        stream: TextIO | None = None,
        initial_acked: Mapping[str, int] | None = None,
    ):
        self._stream = stream if stream is not None else sys.stdout
        self.published_count = 0
        self.delivered_count = 0
        self.delivery_errors = 0
        self._acked_trade_ids: dict[str, int] = dict(initial_acked or {})
        self._state_dirty = False

    @property
    def state_dirty(self) -> bool:
        return self._state_dirty

    def mark_state_saved(self) -> None:
        self._state_dirty = False

    def acked_trade_ids(self) -> dict[str, int]:
        return dict(self._acked_trade_ids)

    def publish(self, record: Mapping[str, Any]) -> None:
        _, value = serialize_trade_message(record)
        product_id = str(record["product_id"])
        trade_id = int(record["trade_id"])

        self._stream.write(value.decode("utf-8") + "\n")
        self._stream.flush()
        self.published_count += 1
        self.delivered_count += 1

        prev = self._acked_trade_ids.get(product_id)
        if prev is None or trade_id > prev:
            self._acked_trade_ids[product_id] = trade_id
            self._state_dirty = True

    def poll(self, timeout: float = 0.0) -> int:
        del timeout
        return 0

    def flush(self, timeout: float = DEFAULT_FLUSH_TIMEOUT_SECONDS) -> int:
        del timeout
        self._stream.flush()
        return 0


def _install_signal_handlers(
    loop: asyncio.AbstractEventLoop, stop_event: asyncio.Event
) -> Callable[[], None]:
    """Wire `SIGINT` and `SIGTERM` to `stop_event.set()` across Linux and Windows."""
    loop_signals: list[signal.Signals] = []
    previous_handlers: list[tuple[signal.Signals, Any]] = []
    is_main_thread = threading.current_thread() is threading.main_thread()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is None:
            continue
        try:
            loop.add_signal_handler(sig, stop_event.set)
            loop_signals.append(sig)
        except (NotImplementedError, RuntimeError, ValueError):
            if not is_main_thread:
                continue
            try:
                prev = signal.getsignal(sig)
                signal.signal(sig, lambda _s, _f: loop.call_soon_threadsafe(stop_event.set))
                previous_handlers.append((sig, prev))
            except (OSError, ValueError):
                continue

    def _restore() -> None:
        for sig in loop_signals:
            with contextlib.suppress(NotImplementedError, RuntimeError, ValueError):
                loop.remove_signal_handler(sig)
        for sig, prev in previous_handlers:
            with contextlib.suppress(OSError, ValueError):
                signal.signal(sig, prev)

    return _restore


def format_stats_line(stats: StreamStats, publisher: TradePublisher) -> str:
    lag_text = f"{stats.last_lag_seconds:.3f}s" if stats.last_lag_seconds is not None else "n/a"
    return (
        f"ws_msgs={stats.ws_messages} ws_trades={stats.ws_trades} "
        f"rest_trades={stats.rest_trades} gaps={stats.gaps} "
        f"delivered={publisher.delivered_count} "
        f"delivery_errors={publisher.delivery_errors} lag={lag_text}"
    )


class ProducerRunner:
    """Orchestrates Coinbase WS + REST backfill, Kafka delivery, state saves, and 60s counters."""

    def __init__(
        self,
        products: Sequence[str],
        *,
        state_file: Path,
        publisher: TradePublisher | None = None,
        bootstrap_servers: str | None = None,
        topic: str = DEFAULT_KAFKA_TOPIC,
        dry_run: bool = False,
        max_backfill_trades: int | None = None,
        run_seconds: float | None = None,
        stats_interval: float = DEFAULT_STATS_INTERVAL_SECONDS,
        state_save_interval: float = DEFAULT_STATE_SAVE_INTERVAL_SECONDS,
        flush_timeout: float = DEFAULT_FLUSH_TIMEOUT_SECONDS,
        stream_client: CoinbaseStreamClient | None = None,
        ws_url: str = COINBASE_WS_URL,
        rest_base_url: str = COINBASE_REST_BASE_URL,
    ):
        if run_seconds is not None and run_seconds <= 0:
            raise ValueError("run_seconds must be > 0")
        if stats_interval <= 0:
            raise ValueError("stats_interval must be > 0")
        if state_save_interval < 0:
            raise ValueError("state_save_interval must be >= 0")

        self.products = tuple(products)
        self.state_file = state_file
        self.run_seconds = run_seconds
        self.stats_interval = stats_interval
        self.state_save_interval = state_save_interval
        self.flush_timeout = flush_timeout

        initial_state = load_state(state_file)
        if initial_state:
            log.info("loaded state file=%s products=%s", state_file, initial_state)

        if publisher is not None:
            self.publisher = publisher
        elif dry_run:
            self.publisher = DryRunPublisher(initial_acked=initial_state)
        else:
            if not bootstrap_servers:
                raise ValueError("bootstrap_servers is required unless dry_run=True")
            self.publisher = KafkaPublisher(
                bootstrap_servers,
                topic=topic,
                initial_acked=initial_state,
            )

        if stream_client is not None:
            self.stream_client = stream_client
        else:
            tracker = GapTracker(initial_state, max_backfill_trades=max_backfill_trades)
            self.stream_client = CoinbaseStreamClient(
                self.products,
                gap_tracker=tracker,
                rest_client=make_rest_client(),
                ws_url=ws_url,
                rest_base_url=rest_base_url,
            )

        self._last_state_save = 0.0

    def _checkpoint_state(self, *, force: bool = False) -> None:
        self.publisher.poll(0)
        if not self.publisher.state_dirty:
            return
        now = time.monotonic()
        if not force and (now - self._last_state_save) < self.state_save_interval:
            return
        acked = self.publisher.acked_trade_ids()
        if acked:
            save_state(self.state_file, acked)
            self.publisher.mark_state_saved()
            self._last_state_save = now

    def _on_trade(self, record: dict[str, Any]) -> None:
        self.publisher.publish(record)
        self._checkpoint_state(force=False)

    def _on_backfill_complete(self, _product_id: str, _start_id: int, _end_id: int, count: int) -> None:
        if count > 0:
            self.publisher.flush(self.flush_timeout)
            self._checkpoint_state(force=True)

    async def _periodic_housekeeping(self, stop_event: asyncio.Event) -> None:
        tick = min(1.0, self.stats_interval)
        next_stats_at = time.monotonic() + self.stats_interval
        while not stop_event.is_set():
            with contextlib.suppress(asyncio.TimeoutError):
                await asyncio.wait_for(stop_event.wait(), timeout=tick)
            if stop_event.is_set():
                break
            self._checkpoint_state(force=False)
            now = time.monotonic()
            if now >= next_stats_at:
                log.info(
                    "stream_counters %s",
                    format_stats_line(self.stream_client.stats, self.publisher),
                )
                while next_stats_at <= now:
                    next_stats_at += self.stats_interval

    async def run_async(
        self, *, stop_event: asyncio.Event | None = None, install_signals: bool = True
    ) -> int:
        stop = stop_event if stop_event is not None else asyncio.Event()
        loop = asyncio.get_running_loop()
        restore_signals = _install_signal_handlers(loop, stop) if install_signals else lambda: None

        housekeeping_task = asyncio.create_task(self._periodic_housekeeping(stop))
        timer_task: asyncio.Task[None] | None = None
        if self.run_seconds is not None:

            async def _stop_after(duration: float) -> None:
                with contextlib.suppress(asyncio.CancelledError):
                    await asyncio.sleep(duration)
                    log.info("run_seconds=%.2fs elapsed; stopping", duration)
                    stop.set()

            timer_task = asyncio.create_task(_stop_after(self.run_seconds))

        remaining = 0
        try:
            await self.stream_client.run(
                self._on_trade,
                stop_event=stop,
                on_backfill_complete=self._on_backfill_complete,
            )
        finally:
            stop.set()
            if timer_task is not None and not timer_task.done():
                timer_task.cancel()
                with contextlib.suppress(BaseException):
                    await timer_task
            if not housekeeping_task.done():
                housekeeping_task.cancel()
            with contextlib.suppress(BaseException):
                await housekeeping_task

            remaining = self.publisher.flush(self.flush_timeout)
            self._checkpoint_state(force=True)
            log.info(
                "stream_shutdown %s remaining=%d",
                format_stats_line(self.stream_client.stats, self.publisher),
                remaining,
            )
            restore_signals()

        return 0 if (self.publisher.delivery_errors == 0 and remaining == 0) else 1

    def run(self) -> int:
        try:
            return asyncio.run(self.run_async(install_signals=True))
        except KeyboardInterrupt:
            return 0


def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m ledgerflow.stream.producer",
        description="Stream Coinbase Exchange matches to Kafka with REST gap backfill.",
    )
    parser.add_argument(
        "--products",
        default=None,
        help="comma-separated Coinbase product IDs (default: COINBASE_PRODUCTS or BTC-USD,ETH-USD)",
    )
    parser.add_argument(
        "--bootstrap",
        default=None,
        help="Kafka bootstrap servers (default: KAFKA_BOOTSTRAP or localhost:19092)",
    )
    parser.add_argument(
        "--topic",
        default=None,
        help=f"Kafka topic (default: KAFKA_TOPIC or {DEFAULT_KAFKA_TOPIC})",
    )
    parser.add_argument(
        "--state-file",
        type=Path,
        default=None,
        help="JSON state file tracking last delivered trade_id per product",
    )
    parser.add_argument(
        "--max-backfill-trades",
        type=int,
        default=None,
        help="maximum trades per product to backfill on a single gap (default: 50000000, about a month)",
    )
    parser.add_argument(
        "--run-seconds",
        type=float,
        default=None,
        help="stop gracefully after N seconds (useful for smoke/integration tests)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="print normalised JSON records to stdout instead of publishing to Kafka",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    try:
        settings = load_stream_settings()
        products = parse_products(args.products) if args.products is not None else settings.products
        bootstrap = args.bootstrap if args.bootstrap is not None else settings.kafka_bootstrap
        topic = args.topic if args.topic is not None else settings.kafka_topic
        state_file = args.state_file if args.state_file is not None else settings.state_file
        max_backfill = (
            args.max_backfill_trades if args.max_backfill_trades is not None else settings.max_backfill_trades
        )
        if max_backfill < 0:
            raise ValueError("--max-backfill-trades must be >= 0")
        if args.run_seconds is not None and args.run_seconds <= 0:
            raise ValueError("--run-seconds must be > 0")
    except ValueError as exc:
        print(f"invalid arguments: {exc}", file=sys.stderr)
        return 2

    try:
        runner = ProducerRunner(
            products,
            state_file=state_file,
            bootstrap_servers=bootstrap,
            topic=topic,
            dry_run=args.dry_run,
            max_backfill_trades=max_backfill,
            run_seconds=args.run_seconds,
        )
        return runner.run()
    except CoinbaseStreamError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
