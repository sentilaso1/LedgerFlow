"""Coinbase Exchange WebSocket client, gap detection, REST backfill, and atomic state file."""

import asyncio
import contextlib
import json
import logging
import os
import random
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from ledgerflow.ingest import USER_AGENT
from ledgerflow.ingest.http import JsonClient
from ledgerflow.stream import DEFAULT_MAX_BACKFILL_TRADES

log = logging.getLogger("ledgerflow.stream")

COINBASE_WS_URL = "wss://ws-feed.exchange.coinbase.com"
COINBASE_REST_BASE_URL = "https://api.exchange.coinbase.com"
REST_PAGE_LIMIT = 1000
BACKFILL_CHUNK_TRADES = 10_000
# Pace Coinbase public REST calls strictly <= 3 req/s (1 / 0.35 ~= 2.86 req/s).
REST_MIN_INTERVAL = 0.2  # 5 req/s, half of the public limit (10 req/s per IP)
REST_BACKFILL_WORKERS = 4
WATCHDOG_TIMEOUT_SECONDS = 10.0
BACKOFF_BASE_SECONDS = 1.0
BACKOFF_MAX_SECONDS = 30.0

MATCH_MESSAGE_TYPES = frozenset({"match", "last_match"})
IGNORED_MESSAGE_TYPES = frozenset({"subscriptions", "heartbeat"})
VALID_SIDES = frozenset({"buy", "sell"})


class CoinbaseStreamError(RuntimeError):
    """Protocol, validation, or state error in the Coinbase streaming client."""


class WatchdogTimeoutError(CoinbaseStreamError):
    """No WebSocket message or heartbeat arrived within the watchdog window."""


def utcnow_iso(now: datetime | None = None) -> str:
    """Return an ISO-8601 UTC timestamp with microsecond precision (`YYYY-MM-DDTHH:MM:SS.ffffffZ`)."""
    if now is None:
        dt = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        dt = now.replace(tzinfo=timezone.utc)
    else:
        dt = now.astimezone(timezone.utc)
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def parse_coinbase_time(value: str) -> datetime:
    """Parse a Coinbase ISO-8601 timestamp into a timezone-aware UTC `datetime`."""
    text = value.strip()
    if not text:
        raise ValueError("empty timestamp")
    if text.endswith("Z"):
        text = f"{text[:-1]}+00:00"
    dt = datetime.fromisoformat(text)
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _require_positive_int(raw: Any, field_name: str) -> int:
    if isinstance(raw, (bool, float)) or raw is None:
        raise CoinbaseStreamError(f"invalid integer {field_name}: {raw!r}")
    if isinstance(raw, int):
        value = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text or not (text.isdigit() or (text.startswith("-") and text[1:].isdigit())):
            raise CoinbaseStreamError(f"invalid integer {field_name}: {raw!r}")
        value = int(text)
    else:
        raise CoinbaseStreamError(f"invalid integer {field_name}: {raw!r}")
    if value < 1:
        raise CoinbaseStreamError(f"{field_name} must be >= 1, got {value}")
    return value


def _require_decimal_str(raw: Any, field_name: str) -> str:
    """Validate a monetary/quantity string without converting through floating point."""
    if isinstance(raw, float):
        raise CoinbaseStreamError(f"{field_name} must be a decimal string, got float {raw!r}")
    if not isinstance(raw, str) or not raw.strip():
        raise CoinbaseStreamError(f"{field_name} must be a non-empty string, got {raw!r}")
    text = raw.strip()
    try:
        parsed = Decimal(text)
    except InvalidOperation as exc:
        raise CoinbaseStreamError(f"invalid decimal {field_name}: {raw!r}") from exc
    if not parsed.is_finite():
        raise CoinbaseStreamError(f"non-finite decimal {field_name}: {raw!r}")
    return text


def _require_non_empty_str(raw: Any, field_name: str) -> str:
    if not isinstance(raw, str) or not raw.strip():
        raise CoinbaseStreamError(f"missing or invalid {field_name}: {raw!r}")
    return raw.strip()


def _optional_str(raw: Any, field_name: str) -> str | None:
    if raw is None:
        return None
    return _require_non_empty_str(raw, field_name)


def _require_side(raw: Any) -> str:
    side = _require_non_empty_str(raw, "side").lower()
    if side not in VALID_SIDES:
        raise CoinbaseStreamError(f"unexpected trade side {raw!r}")
    return side


def _require_time_str(raw: Any) -> str:
    text = _require_non_empty_str(raw, "time")
    try:
        parse_coinbase_time(text)
    except ValueError as exc:
        raise CoinbaseStreamError(f"invalid ISO timestamp {raw!r}") from exc
    return text


def parse_ws_frame(raw: str | bytes) -> dict[str, Any]:
    """Decode a WebSocket JSON text/bytes frame, preserving floating-point literals as text."""
    try:
        text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
        payload = json.loads(text, parse_float=str)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CoinbaseStreamError(f"invalid WebSocket JSON frame: {exc}") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("type"), str):
        raise CoinbaseStreamError(f"unexpected WebSocket message payload: {payload!r}")
    return payload


def normalize_ws_match(msg: Mapping[str, Any], *, received_at: str | None = None) -> dict[str, Any]:
    """Normalise a WebSocket `match` or `last_match` payload to the `coinbase.matches` contract."""
    msg_type = msg.get("type")
    if msg_type not in MATCH_MESSAGE_TYPES:
        raise CoinbaseStreamError(f"expected match or last_match, got {msg_type!r}")
    return {
        "trade_id": _require_positive_int(msg.get("trade_id"), "trade_id"),
        "product_id": _require_non_empty_str(msg.get("product_id"), "product_id"),
        "price": _require_decimal_str(msg.get("price"), "price"),
        "size": _require_decimal_str(msg.get("size"), "size"),
        "side": _require_side(msg.get("side")),
        "time": _require_time_str(msg.get("time")),
        "sequence": _require_positive_int(msg.get("sequence"), "sequence"),
        "maker_order_id": _optional_str(msg.get("maker_order_id"), "maker_order_id"),
        "taker_order_id": _optional_str(msg.get("taker_order_id"), "taker_order_id"),
        "_source": "ws",
        "_received_at": received_at or utcnow_iso(),
    }


def normalize_rest_trade(
    msg: Mapping[str, Any], product_id: str, *, received_at: str | None = None
) -> dict[str, Any]:
    """Normalise a Coinbase REST `/products/<product>/trades` item to the Kafka contract."""
    clean_product = _require_non_empty_str(product_id, "product_id")
    return {
        "trade_id": _require_positive_int(msg.get("trade_id"), "trade_id"),
        "product_id": clean_product,
        "price": _require_decimal_str(msg.get("price"), "price"),
        "size": _require_decimal_str(msg.get("size"), "size"),
        "side": _require_side(msg.get("side")),
        "time": _require_time_str(msg.get("time")),
        "sequence": None,
        "maker_order_id": None,
        "taker_order_id": None,
        "_source": "rest",
        "_received_at": received_at or utcnow_iso(),
    }


@dataclass(frozen=True)
class TradeRange:
    """Inclusive contiguous trade_id interval `[start_id, end_id]`."""

    start_id: int
    end_id: int

    def __post_init__(self) -> None:
        if self.start_id < 1 or self.end_id < self.start_id:
            raise ValueError(f"invalid TradeRange [{self.start_id}, {self.end_id}]")

    @property
    def count(self) -> int:
        return self.end_id - self.start_id + 1

    def to_ids(self) -> list[int]:
        return list(range(self.start_id, self.end_id + 1))


@dataclass(frozen=True)
class GapDecision:
    """Result of comparing an incoming `trade_id` against the last known `trade_id`."""

    missing: TradeRange | None
    raw_missing: TradeRange | None
    next_last_trade_id: int
    is_duplicate: bool = False
    is_out_of_order: bool = False
    capped: bool = False
    skipped_count: int = 0

    @property
    def should_emit_incoming(self) -> bool:
        return not self.is_duplicate and not self.is_out_of_order


def compute_gap(
    last_trade_id: int | None,
    trade_id: int,
    *,
    max_backfill_trades: int | None = DEFAULT_MAX_BACKFILL_TRADES,
) -> GapDecision:
    """Pure transition computing any missing `[last + 1, new - 1]` range and updated watermark."""
    if trade_id < 1:
        raise ValueError(f"trade_id must be >= 1, got {trade_id}")
    if last_trade_id is not None and last_trade_id < 1:
        raise ValueError(f"last_trade_id must be >= 1, got {last_trade_id}")
    if max_backfill_trades is not None and max_backfill_trades < 0:
        raise ValueError(f"max_backfill_trades must be >= 0, got {max_backfill_trades}")

    if last_trade_id is None:
        return GapDecision(missing=None, raw_missing=None, next_last_trade_id=trade_id)
    if trade_id == last_trade_id:
        return GapDecision(
            missing=None,
            raw_missing=None,
            next_last_trade_id=last_trade_id,
            is_duplicate=True,
        )
    if trade_id < last_trade_id:
        return GapDecision(
            missing=None,
            raw_missing=None,
            next_last_trade_id=last_trade_id,
            is_out_of_order=True,
        )
    if trade_id == last_trade_id + 1:
        return GapDecision(missing=None, raw_missing=None, next_last_trade_id=trade_id)

    raw = TradeRange(last_trade_id + 1, trade_id - 1)
    if max_backfill_trades is not None and raw.count > max_backfill_trades:
        if max_backfill_trades == 0:
            return GapDecision(
                missing=None,
                raw_missing=raw,
                next_last_trade_id=trade_id,
                capped=True,
                skipped_count=raw.count,
            )
        effective = TradeRange(trade_id - max_backfill_trades, trade_id - 1)
        return GapDecision(
            missing=effective,
            raw_missing=raw,
            next_last_trade_id=trade_id,
            capped=True,
            skipped_count=raw.count - effective.count,
        )
    return GapDecision(missing=raw, raw_missing=raw, next_last_trade_id=trade_id)


def missing_trade_ids(
    trade_ids: Iterable[int],
    *,
    start_id: int | None = None,
    end_id: int | None = None,
) -> list[int]:
    """Pure check returning missing IDs in `[start_id, end_id]` (or `[min, max]`), sorted ascending.

    Handles duplicates and out-of-order arrivals cleanly.
    """
    seen: set[int] = set()
    for tid in trade_ids:
        if isinstance(tid, bool) or not isinstance(tid, int) or tid < 1:
            raise ValueError(f"trade_id must be positive int, got {tid!r}")
        seen.add(tid)

    if start_id is not None and start_id < 1:
        raise ValueError(f"start_id must be >= 1, got {start_id}")
    if end_id is not None and end_id < 1:
        raise ValueError(f"end_id must be >= 1, got {end_id}")

    if not seen:
        if start_id is not None and end_id is not None and start_id <= end_id:
            return list(range(start_id, end_id + 1))
        return []

    lo = start_id if start_id is not None else min(seen)
    hi = end_id if end_id is not None else max(seen)
    if lo > hi:
        return []
    return [tid for tid in range(lo, hi + 1) if tid not in seen]


class GapTracker:
    """Per-product monotonic high-water mark tracker for consecutive `trade_id`s."""

    def __init__(
        self,
        initial_state: Mapping[str, int] | None = None,
        *,
        max_backfill_trades: int | None = DEFAULT_MAX_BACKFILL_TRADES,
    ):
        if max_backfill_trades is not None and max_backfill_trades < 0:
            raise ValueError("max_backfill_trades must be >= 0")
        self.max_backfill_trades = max_backfill_trades
        self._last: dict[str, int] = {}
        if initial_state:
            for product, tid in initial_state.items():
                self._last[_require_non_empty_str(product, "product_id")] = _require_positive_int(
                    tid, f"last_trade_id[{product}]"
                )

    def last_trade_id(self, product_id: str) -> int | None:
        return self._last.get(product_id)

    def check(self, product_id: str, trade_id: int) -> GapDecision:
        """Inspect incoming `trade_id` without advancing internal state."""
        return compute_gap(
            self._last.get(product_id),
            trade_id,
            max_backfill_trades=self.max_backfill_trades,
        )

    def advance(self, product_id: str, trade_id: int) -> None:
        """Advance `product_id` high-water mark monotonically."""
        if trade_id < 1:
            raise ValueError(f"trade_id must be >= 1, got {trade_id}")
        prev = self._last.get(product_id)
        if prev is None or trade_id > prev:
            self._last[product_id] = trade_id

    def observe(self, product_id: str, trade_id: int) -> GapDecision:
        """Compute gap decision and immediately advance the watermark."""
        decision = self.check(product_id, trade_id)
        self.advance(product_id, decision.next_last_trade_id)
        return decision

    def snapshot(self) -> dict[str, int]:
        return dict(self._last)


@dataclass(frozen=True)
class RestPage:
    """Planned Coinbase REST `/products/<product>/trades` page (`after` returns `< after`)."""

    product_id: str
    after: int
    limit: int
    start_id: int
    end_id: int

    def url(self, base_url: str = COINBASE_REST_BASE_URL) -> str:
        params = urlencode({"limit": self.limit, "after": self.after})
        return f"{base_url.rstrip('/')}/products/{self.product_id}/trades?{params}"


def plan_rest_pages(
    product_id: str,
    start_id: int,
    end_id: int,
    *,
    page_size: int = REST_PAGE_LIMIT,
) -> list[RestPage]:
    """Pure planner returning the newest-to-oldest REST pages covering `[start_id, end_id]`.

    Coinbase `GET /products/<product>/trades?limit=L&after=X` returns up to `L` trades with
    `trade_id < X`, ordered newest first. Starting at `after = end_id + 1` and stepping
    backwards by `min(page_size, cursor - start_id)` covers `[start_id, end_id]` completely.
    """
    clean_product = _require_non_empty_str(product_id, "product_id")
    if start_id < 1:
        raise ValueError(f"start_id must be >= 1, got {start_id}")
    if page_size < 1 or page_size > REST_PAGE_LIMIT:
        raise ValueError(f"page_size must be in 1..{REST_PAGE_LIMIT}, got {page_size}")
    if start_id > end_id:
        return []

    pages: list[RestPage] = []
    cursor = end_id + 1
    while cursor > start_id:
        count = min(page_size, cursor - start_id)
        page_start = cursor - count
        page_end = cursor - 1
        pages.append(
            RestPage(
                product_id=clean_product,
                after=cursor,
                limit=count,
                start_id=page_start,
                end_id=page_end,
            )
        )
        cursor = page_start
    return pages


def make_rest_client(
    *,
    min_interval: float = REST_MIN_INTERVAL,
    opener: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    retries: int = 5,
    timeout: float = 30.0,
    base_delay: float = 1.0,
) -> JsonClient:
    """Create a `JsonClient` paced at <= 5 req/s with LedgerFlow's fixed User-Agent."""
    return JsonClient(
        opener=opener,
        sleep=sleep,
        retries=retries,
        timeout=timeout,
        base_delay=base_delay,
        min_interval=min_interval,
    )


def fetch_rest_backfill(
    client: JsonClient,
    product_id: str,
    start_id: int,
    end_id: int,
    *,
    base_url: str = COINBASE_REST_BASE_URL,
    page_size: int = REST_PAGE_LIMIT,
    received_at_fn: Callable[[], str] = utcnow_iso,
) -> list[dict[str, Any]]:
    """Fetch missing trades in `[start_id, end_id]` via REST and return normalised oldest-first."""
    pages = plan_rest_pages(product_id, start_id, end_id, page_size=page_size)
    if not pages:
        return []

    def fetch(page: RestPage) -> list[dict[str, Any]]:
        resp = client.get_json(page.url(base_url))
        if not isinstance(resp.payload, list):
            raise CoinbaseStreamError(
                f"expected JSON list from {page.url(base_url)}, got {type(resp.payload).__name__}"
            )
        received_at = received_at_fn()
        records = []
        for raw_item in resp.payload:
            if not isinstance(raw_item, Mapping):
                raise CoinbaseStreamError(f"unexpected REST trade item: {raw_item!r}")
            records.append(normalize_rest_trade(raw_item, product_id, received_at=received_at))
        return records

    # Pages are independent id ranges; the client's shared pacer keeps the total request rate bounded.
    by_id: dict[int, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=REST_BACKFILL_WORKERS) as pool:
        for records in pool.map(fetch, pages):
            for rec in records:
                if start_id <= rec["trade_id"] <= end_id:
                    by_id.setdefault(rec["trade_id"], rec)

    expected = end_id - start_id + 1
    if len(by_id) != expected:
        # trade_ids are consecutive, so a short range is an incomplete answer: never skip past it silently
        raise CoinbaseStreamError(
            f"incomplete REST backfill {product_id} {start_id}..{end_id}: got {len(by_id)} of {expected}"
        )
    return [by_id[tid] for tid in sorted(by_id)]


def backfill_chunks(start_id: int, end_id: int, chunk_size: int) -> Iterator[tuple[int, int]]:
    """Split `[start_id, end_id]` into consecutive inclusive chunks, oldest first."""
    if chunk_size < 1:
        raise ValueError(f"chunk_size must be >= 1, got {chunk_size}")
    for lo in range(start_id, end_id + 1, chunk_size):
        yield lo, min(lo + chunk_size - 1, end_id)


def load_state(path: Path) -> dict[str, int]:
    """Load `{product_id: last_trade_id}` from `path`, returning `{}` if the file does not exist."""
    if not path.is_file():
        return {}
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise CoinbaseStreamError(f"failed to read state file {path}: {exc}") from exc
    if not isinstance(doc, dict):
        raise CoinbaseStreamError(f"invalid state file {path}: expected JSON object")
    raw_products = doc.get("products", doc) if "products" in doc else doc
    if not isinstance(raw_products, dict):
        raise CoinbaseStreamError(f"invalid state file {path}: 'products' must be an object")

    result: dict[str, int] = {}
    for key, val in raw_products.items():
        if key == "updated_at":
            continue
        product = _require_non_empty_str(key, "state product_id")
        result[product] = _require_positive_int(val, f"state[{product}]")
    return result


def save_state(
    path: Path,
    products: Mapping[str, int],
    *,
    updated_at: str | None = None,
) -> None:
    """Atomically persist `{product_id: last_trade_id}` via temp file + fsync + rename."""
    clean: dict[str, int] = {}
    for key, val in sorted(products.items()):
        product = _require_non_empty_str(key, "state product_id")
        clean[product] = _require_positive_int(val, f"state[{product}]")

    payload = {
        "products": clean,
        "updated_at": updated_at or utcnow_iso(),
    }
    encoded = (json.dumps(payload, indent=2) + "\n").encode("utf-8")

    path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = path.parent / f".{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    try:
        with tmp_path.open("wb") as fh:
            fh.write(encoded)
            fh.flush()
            os.fsync(fh.fileno())
        tmp_path.replace(path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def backoff_delay(
    attempt: int,
    *,
    base_delay: float = BACKOFF_BASE_SECONDS,
    max_delay: float = BACKOFF_MAX_SECONDS,
    jitter_ratio: float = 0.0,
    rand: Callable[[], float] = random.random,
) -> float:
    """Compute exponential reconnect backoff delay (0-based `attempt`), capped at `max_delay`."""
    if attempt < 0:
        raise ValueError(f"attempt must be >= 0, got {attempt}")
    if base_delay <= 0:
        raise ValueError(f"base_delay must be > 0, got {base_delay}")
    if max_delay < base_delay:
        raise ValueError(f"max_delay ({max_delay}) must be >= base_delay ({base_delay})")
    if not (0.0 <= jitter_ratio < 1.0):
        raise ValueError(f"jitter_ratio must be in [0.0, 1.0), got {jitter_ratio}")

    delay = min(max_delay, base_delay * (2**attempt))
    if jitter_ratio > 0.0:
        factor = 1.0 + jitter_ratio * (2.0 * rand() - 1.0)
        delay = min(max_delay, max(0.0, delay * factor))
    return delay


def backoff_schedule(
    attempts: int,
    *,
    base_delay: float = BACKOFF_BASE_SECONDS,
    max_delay: float = BACKOFF_MAX_SECONDS,
) -> list[float]:
    """Return the deterministic exponential backoff schedule for `0 .. attempts - 1`."""
    if attempts < 0:
        raise ValueError(f"attempts must be >= 0, got {attempts}")
    return [
        backoff_delay(i, base_delay=base_delay, max_delay=max_delay, jitter_ratio=0.0)
        for i in range(attempts)
    ]


def build_subscribe_message(products: Sequence[str]) -> dict[str, Any]:
    """Build the Coinbase Exchange WebSocket subscription request for `matches` + `heartbeat`."""
    if not products:
        raise ValueError("at least one product_id is required to subscribe")
    return {
        "type": "subscribe",
        "product_ids": list(products),
        "channels": ["matches", "heartbeat"],
    }


@dataclass
class StreamStats:
    ws_messages: int = 0
    ws_trades: int = 0
    rest_trades: int = 0
    gaps: int = 0
    capped_gaps: int = 0
    reconnects: int = 0
    last_lag_seconds: float | None = None


@contextlib.asynccontextmanager
async def _default_ws_connect(url: str) -> AsyncIterator[Any]:
    try:
        from websockets.asyncio.client import connect
    except ImportError:
        try:
            import websockets  # type: ignore[no-redef]
        except ImportError as exc:
            raise CoinbaseStreamError(
                "websockets is required for live streaming; install with `pip install -e '.[stream]'`"
            ) from exc
        connect = websockets.connect

    async with connect(
        url,
        user_agent_header=USER_AGENT,
        open_timeout=WATCHDOG_TIMEOUT_SECONDS,
        ping_interval=5.0,
        ping_timeout=5.0,
        close_timeout=5.0,
    ) as ws:
        yield ws


async def _default_wait_backoff(delay: float, stop_event: asyncio.Event) -> None:
    if delay <= 0:
        return
    with contextlib.suppress(asyncio.TimeoutError):
        await asyncio.wait_for(stop_event.wait(), timeout=delay)


async def _recv_or_stop(ws: Any, stop_event: asyncio.Event, *, timeout: float) -> str | bytes | None:
    """Await `ws.recv()` with a `timeout`-second watchdog while waking immediately on `stop_event`."""
    if stop_event.is_set():
        return None
    recv_task = asyncio.create_task(ws.recv())
    stop_task = asyncio.create_task(stop_event.wait())
    try:
        done, _ = await asyncio.wait(
            {recv_task, stop_task},
            timeout=timeout,
            return_when=asyncio.FIRST_COMPLETED,
        )
        if stop_task in done or stop_event.is_set():
            if not recv_task.done():
                recv_task.cancel()
            with contextlib.suppress(BaseException):
                await recv_task
            return None
        if not done:
            recv_task.cancel()
            with contextlib.suppress(BaseException):
                await recv_task
            raise WatchdogTimeoutError(f"no WebSocket message received for {timeout:.1f}s")
        return recv_task.result()
    finally:
        if not stop_task.done():
            stop_task.cancel()
            with contextlib.suppress(BaseException):
                await stop_task


class CoinbaseStreamClient:
    """Asyncio Coinbase WebSocket subscriber with 10s watchdog, reconnect backoff, and REST backfill."""

    def __init__(
        self,
        products: Sequence[str],
        *,
        gap_tracker: GapTracker | None = None,
        rest_client: JsonClient | None = None,
        ws_url: str = COINBASE_WS_URL,
        rest_base_url: str = COINBASE_REST_BASE_URL,
        watchdog_timeout: float = WATCHDOG_TIMEOUT_SECONDS,
        backoff_base: float = BACKOFF_BASE_SECONDS,
        backoff_max: float = BACKOFF_MAX_SECONDS,
        backoff_jitter: float = 0.1,
        ws_connect: Callable[[str], Any] | None = None,
        wait_backoff: Callable[[float, asyncio.Event], Awaitable[None]] | None = None,
        max_reconnects: int | None = None,
    ):
        if not products:
            raise ValueError("products must not be empty")
        if watchdog_timeout <= 0:
            raise ValueError("watchdog_timeout must be > 0")
        self.products = tuple(products)
        self.gap_tracker = gap_tracker if gap_tracker is not None else GapTracker()
        self.rest_client = rest_client if rest_client is not None else make_rest_client()
        self.ws_url = ws_url
        self.rest_base_url = rest_base_url
        self.watchdog_timeout = watchdog_timeout
        self.backoff_base = backoff_base
        self.backoff_max = backoff_max
        self.backoff_jitter = backoff_jitter
        self._ws_connect = ws_connect or _default_ws_connect
        self._wait_backoff = wait_backoff or _default_wait_backoff
        self.max_reconnects = max_reconnects
        self.stats = StreamStats()

    async def run(
        self,
        on_trade: Callable[[dict[str, Any]], None],
        *,
        stop_event: asyncio.Event | None = None,
        on_backfill_complete: Callable[[str, int, int, int], None] | None = None,
    ) -> StreamStats:
        """Connect, subscribe, backfill gaps, and emit normalised trades until `stop_event` is set."""
        stop = stop_event if stop_event is not None else asyncio.Event()
        attempt = 0

        while not stop.is_set():
            received_any = False
            try:
                async with self._ws_connect(self.ws_url) as ws:
                    sub_payload = json.dumps(build_subscribe_message(self.products))
                    await asyncio.wait_for(ws.send(sub_payload), timeout=self.watchdog_timeout)
                    log.info(
                        "connected url=%s products=%s",
                        self.ws_url,
                        ",".join(self.products),
                    )
                    while not stop.is_set():
                        raw = await _recv_or_stop(ws, stop, timeout=self.watchdog_timeout)
                        if raw is None:
                            return self.stats
                        if not received_any:
                            received_any = True
                            attempt = 0
                        await self._handle_frame(raw, on_trade, on_backfill_complete, stop)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                if stop.is_set():
                    break
                self.stats.reconnects += 1
                if self.max_reconnects is not None and self.stats.reconnects > self.max_reconnects:
                    raise
                delay = backoff_delay(
                    attempt,
                    base_delay=self.backoff_base,
                    max_delay=self.backoff_max,
                    jitter_ratio=self.backoff_jitter,
                )
                log.warning(
                    "WebSocket disconnected (%s); reconnect #%d in %.2fs",
                    exc,
                    self.stats.reconnects,
                    delay,
                )
                attempt += 1
                await self._wait_backoff(delay, stop)

        return self.stats

    async def _handle_frame(
        self,
        raw: str | bytes,
        on_trade: Callable[[dict[str, Any]], None],
        on_backfill_complete: Callable[[str, int, int, int], None] | None,
        stop: asyncio.Event | None = None,
    ) -> None:
        received_dt = datetime.now(timezone.utc)
        received_iso = utcnow_iso(received_dt)
        self.stats.ws_messages += 1

        msg = parse_ws_frame(raw)
        raw_time = msg.get("time")
        if isinstance(raw_time, str) and raw_time.strip():
            with contextlib.suppress(ValueError):
                event_dt = parse_coinbase_time(raw_time)
                self.stats.last_lag_seconds = max(0.0, (received_dt - event_dt).total_seconds())

        msg_type = msg["type"]
        if msg_type in IGNORED_MESSAGE_TYPES:
            return
        if msg_type == "error":
            reason = msg.get("reason")
            detail = f"{msg.get('message')} ({reason})" if reason else str(msg.get("message"))
            raise CoinbaseStreamError(f"Coinbase WebSocket error: {detail}")
        if msg_type not in MATCH_MESSAGE_TYPES:
            return

        ws_record = normalize_ws_match(msg, received_at=received_iso)
        product_id = ws_record["product_id"]
        if product_id not in self.products:
            return

        decision = self.gap_tracker.check(product_id, ws_record["trade_id"])
        if decision.raw_missing is not None:
            self.stats.gaps += 1
            if decision.capped:
                self.stats.capped_gaps += 1
                log.warning(
                    "backfill capped product=%s raw_from=%d raw_to=%d raw_count=%d "
                    "max_backfill_trades=%s skipped=%d",
                    product_id,
                    decision.raw_missing.start_id,
                    decision.raw_missing.end_id,
                    decision.raw_missing.count,
                    self.gap_tracker.max_backfill_trades,
                    decision.skipped_count,
                )
            if decision.missing is not None:
                start_id = decision.missing.start_id
                end_id = decision.missing.end_id
                # Oldest first in bounded chunks: memory stays flat and an interrupted backfill resumes
                # after the last complete chunk instead of starting over.
                for lo, hi in backfill_chunks(start_id, end_id, BACKFILL_CHUNK_TRADES):
                    if stop is not None and stop.is_set():
                        # Do not emit the live trade: that would move the tracker past the unfilled ids.
                        log.info(
                            "backfill paused by shutdown product=%s next=%d remaining=%d",
                            product_id,
                            lo,
                            end_id - lo + 1,
                        )
                        return
                    rest_records = await asyncio.to_thread(
                        fetch_rest_backfill,
                        self.rest_client,
                        product_id,
                        lo,
                        hi,
                        base_url=self.rest_base_url,
                    )
                    for rec in rest_records:
                        on_trade(rec)
                    self.stats.rest_trades += len(rest_records)
                    self.gap_tracker.advance(product_id, hi)
                    log.info(
                        "backfill product=%s from=%d to=%d count=%d remaining=%d",
                        product_id,
                        lo,
                        hi,
                        len(rest_records),
                        end_id - hi,
                    )
                    if on_backfill_complete is not None:
                        on_backfill_complete(product_id, lo, hi, len(rest_records))

        if decision.should_emit_incoming:
            on_trade(ws_record)
            self.stats.ws_trades += 1
        self.gap_tracker.advance(product_id, decision.next_last_trade_id)
