import asyncio
import contextlib
import io
import json
from email.message import Message
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import pytest

from ledgerflow.ingest import USER_AGENT
from ledgerflow.ingest.http import HttpError
from ledgerflow.stream import coinbase, parse_products
from ledgerflow.stream.coinbase import (
    CoinbaseStreamClient,
    CoinbaseStreamError,
    GapTracker,
    TradeRange,
    backoff_delay,
    backoff_schedule,
    build_subscribe_message,
    compute_gap,
    fetch_rest_backfill,
    load_state,
    make_rest_client,
    missing_trade_ids,
    normalize_rest_trade,
    normalize_ws_match,
    parse_ws_frame,
    plan_rest_pages,
    save_state,
)

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "coinbase"
EXPECTED_CONTRACT_KEYS = (
    "trade_id",
    "product_id",
    "price",
    "size",
    "side",
    "time",
    "sequence",
    "maker_order_id",
    "taker_order_id",
    "_source",
    "_received_at",
)


class _FakeHttpResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None):
        self._buf = io.BytesIO(body)
        msg = Message()
        for key, value in (headers or {}).items():
            msg[key] = value
        self.headers = msg

    def read(self, size: int = -1) -> bytes:
        return self._buf.read(size)

    def __enter__(self) -> "_FakeHttpResponse":
        return self

    def __exit__(self, *_: Any) -> None:
        return None


def _load_ws_fixture_lines() -> list[str]:
    return [
        line
        for line in (FIXTURES_DIR / "ws_matches.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def _load_rest_fixture_bytes() -> bytes:
    return (FIXTURES_DIR / "rest_trades.json").read_bytes()


def test_parse_products_normalises_and_deduplicates():
    assert parse_products(" btc-usd , ETH-USD,btc-usd ") == ("BTC-USD", "ETH-USD")
    with pytest.raises(ValueError):
        parse_products(" , ")
    with pytest.raises(ValueError):
        parse_products("INVALID")


def test_compute_gap_first_consecutive_gap_duplicate_and_out_of_order():
    first = compute_gap(None, 100)
    assert first.missing is None
    assert first.raw_missing is None
    assert first.next_last_trade_id == 100
    assert first.should_emit_incoming is True

    consecutive = compute_gap(100, 101)
    assert consecutive.missing is None
    assert consecutive.next_last_trade_id == 101
    assert consecutive.should_emit_incoming is True

    gapped = compute_gap(101, 105)
    assert gapped.missing == TradeRange(102, 104)
    assert gapped.missing.to_ids() == [102, 103, 104]
    assert gapped.next_last_trade_id == 105
    assert gapped.capped is False
    assert gapped.should_emit_incoming is True

    duplicate = compute_gap(105, 105)
    assert duplicate.missing is None
    assert duplicate.is_duplicate is True
    assert duplicate.is_out_of_order is False
    assert duplicate.next_last_trade_id == 105
    assert duplicate.should_emit_incoming is False

    out_of_order = compute_gap(105, 103)
    assert out_of_order.missing is None
    assert out_of_order.is_out_of_order is True
    assert out_of_order.is_duplicate is False
    assert out_of_order.next_last_trade_id == 105
    assert out_of_order.should_emit_incoming is False


def test_compute_gap_caps_large_backfill_to_most_recent_window():
    capped = compute_gap(100, 1000, max_backfill_trades=200)
    assert capped.capped is True
    assert capped.raw_missing == TradeRange(101, 999)
    assert capped.missing == TradeRange(800, 999)
    assert capped.missing.count == 200
    assert capped.skipped_count == 699
    assert capped.next_last_trade_id == 1000

    zero_cap = compute_gap(100, 110, max_backfill_trades=0)
    assert zero_cap.capped is True
    assert zero_cap.missing is None
    assert zero_cap.raw_missing == TradeRange(101, 109)
    assert zero_cap.skipped_count == 9


def test_missing_trade_ids_handles_duplicates_and_out_of_order():
    observed = [105, 101, 103, 101, 102, 105]
    assert missing_trade_ids(observed) == [104]
    assert missing_trade_ids(observed, start_id=100, end_id=107) == [100, 104, 106, 107]
    assert missing_trade_ids([], start_id=50, end_id=52) == [50, 51, 52]
    assert missing_trade_ids([]) == []


def test_gap_tracker_isolates_products_and_never_regresses():
    tracker = GapTracker({"BTC-USD": 200})
    assert tracker.observe("BTC-USD", 198).is_out_of_order is True
    assert tracker.last_trade_id("BTC-USD") == 200
    assert tracker.observe("BTC-USD", 201).missing is None
    assert tracker.observe("ETH-USD", 50).missing is None
    assert tracker.observe("ETH-USD", 53).missing == TradeRange(51, 52)
    assert tracker.snapshot() == {"BTC-USD": 201, "ETH-USD": 53}


def test_plan_rest_pages_covers_exact_range_newest_to_oldest():
    assert plan_rest_pages("BTC-USD", 105, 104) == []

    single = plan_rest_pages("BTC-USD", 500, 500)
    assert len(single) == 1
    assert single[0].after == 501
    assert single[0].limit == 1
    assert single[0].start_id == 500
    assert single[0].end_id == 500

    exact_page = plan_rest_pages("BTC-USD", 1001, 2000, page_size=1000)
    assert len(exact_page) == 1
    assert (exact_page[0].after, exact_page[0].limit) == (2001, 1000)

    multi = plan_rest_pages("BTC-USD", 1001, 3500, page_size=1000)
    assert [(p.after, p.limit, p.start_id, p.end_id) for p in multi] == [
        (3501, 1000, 2501, 3500),
        (2501, 1000, 1501, 2500),
        (1501, 500, 1001, 1500),
    ]
    covered = sorted(tid for p in multi for tid in range(p.start_id, p.end_id + 1))
    assert covered == list(range(1001, 3501))

    parsed = urlparse(multi[0].url("https://api.exchange.coinbase.com"))
    assert parsed.path == "/products/BTC-USD/trades"
    assert parse_qs(parsed.query) == {"limit": ["1000"], "after": ["3501"]}


def test_normalize_ws_and_rest_preserve_price_and_size_as_strings():
    ws_frames = [parse_ws_frame(line) for line in _load_ws_fixture_lines()]
    last_match = next(m for m in ws_frames if m["type"] == "last_match" and m["product_id"] == "BTC-USD")
    match = next(m for m in ws_frames if m["type"] == "match" and m["trade_id"] == 594820102)

    fixed_ts = "2026-12-22T16:00:00.123456Z"
    norm_last = normalize_ws_match(last_match, received_at=fixed_ts)
    assert tuple(norm_last.keys()) == EXPECTED_CONTRACT_KEYS
    assert norm_last["trade_id"] == 594820101
    assert isinstance(norm_last["trade_id"], int)
    assert norm_last["price"] == "43825.12"
    assert isinstance(norm_last["price"], str)
    assert norm_last["size"] == "0.00105412"
    assert isinstance(norm_last["size"], str)
    assert norm_last["sequence"] == 73294810214
    assert norm_last["_source"] == "ws"
    assert norm_last["_received_at"] == fixed_ts

    norm_match = normalize_ws_match(match, received_at=fixed_ts)
    assert norm_match["size"] == "0.02500000"  # trailing zeros preserved
    assert norm_match["maker_order_id"] == "91c3e804-6421-4d09-8312-5f70a1b4c229"
    assert norm_match["taker_order_id"] == "1e84b310-772a-4c95-a640-3d92f018e517"

    rest_items = json.loads(_load_rest_fixture_bytes().decode("utf-8"))
    norm_rest = normalize_rest_trade(rest_items[0], "BTC-USD", received_at=fixed_ts)
    assert tuple(norm_rest.keys()) == EXPECTED_CONTRACT_KEYS
    assert norm_rest["trade_id"] == 594820105
    assert norm_rest["product_id"] == "BTC-USD"
    assert norm_rest["price"] == "43826.00000000"  # 8-decimal trailing zeros preserved
    assert norm_rest["size"] == "0.01500000"
    assert norm_rest["sequence"] is None
    assert norm_rest["maker_order_id"] is None
    assert norm_rest["taker_order_id"] is None
    assert norm_rest["_source"] == "rest"

    bad_float = dict(match, price=43825.5)
    with pytest.raises(CoinbaseStreamError, match="float"):
        normalize_ws_match(bad_float)


def test_fetch_rest_backfill_filters_sorts_oldest_first_and_sends_user_agent():
    seen_requests: list[tuple[str, str | None]] = []
    fixture_body = _load_rest_fixture_bytes()

    def fake_opener(request: Any, timeout: float = 30.0) -> _FakeHttpResponse:
        del timeout
        seen_requests.append((request.full_url, request.get_header("User-agent")))
        return _FakeHttpResponse(fixture_body)

    client = make_rest_client(min_interval=0.0, opener=fake_opener, sleep=lambda _: None)
    records = fetch_rest_backfill(
        client,
        "BTC-USD",
        594820103,
        594820105,
        received_at_fn=lambda: "2026-12-22T16:00:01.000000Z",
    )

    assert len(seen_requests) == 1
    assert seen_requests[0][1] == USER_AGENT
    assert [r["trade_id"] for r in records] == [594820103, 594820104, 594820105]
    assert all(r["_source"] == "rest" for r in records)
    assert records[2]["price"] == "43826.00000000"


def test_state_file_round_trip_and_atomic_overwrite(tmp_path: Path):
    state_path = tmp_path / "nested" / "producer_state.json"
    assert load_state(state_path) == {}

    save_state(
        state_path,
        {"BTC-USD": 594820106, "ETH-USD": 481203401},
        updated_at="2026-12-22T16:00:00.000000Z",
    )
    assert load_state(state_path) == {"BTC-USD": 594820106, "ETH-USD": 481203401}
    assert list(state_path.parent.glob("*.tmp")) == []

    save_state(state_path, {"BTC-USD": 594820200, "ETH-USD": 481203500})
    assert load_state(state_path) == {"BTC-USD": 594820200, "ETH-USD": 481203500}
    assert list(state_path.parent.glob("*.tmp")) == []

    state_path.write_text('{"products": {"BTC-USD": 0}}', encoding="utf-8")
    with pytest.raises(CoinbaseStreamError):
        load_state(state_path)


def test_reconnect_backoff_schedule_and_jitter_bounds():
    assert backoff_schedule(8, base_delay=1.0, max_delay=30.0) == [
        1.0,
        2.0,
        4.0,
        8.0,
        16.0,
        30.0,
        30.0,
        30.0,
    ]
    low = backoff_delay(2, base_delay=1.0, max_delay=30.0, jitter_ratio=0.25, rand=lambda: 0.0)
    high = backoff_delay(2, base_delay=1.0, max_delay=30.0, jitter_ratio=0.25, rand=lambda: 1.0)
    capped = backoff_delay(9, base_delay=1.0, max_delay=30.0, jitter_ratio=0.25, rand=lambda: 1.0)
    assert low == pytest.approx(3.0)
    assert high == pytest.approx(5.0)
    assert capped == pytest.approx(30.0)

    with pytest.raises(ValueError):
        backoff_delay(-1)
    with pytest.raises(ValueError):
        backoff_delay(0, base_delay=10.0, max_delay=5.0)
    with pytest.raises(ValueError):
        backoff_delay(0, jitter_ratio=1.0)


class _ScriptedWebSocket:
    def __init__(
        self,
        frames: list[str | Exception],
        *,
        on_exhausted: str = "stop",
        stop_event: asyncio.Event,
    ):
        self._frames = list(frames)
        self._on_exhausted = on_exhausted
        self._stop = stop_event
        self.sent: list[dict[str, Any]] = []

    async def send(self, payload: str) -> None:
        self.sent.append(json.loads(payload))

    async def recv(self) -> str:
        if self._frames:
            item = self._frames.pop(0)
            if isinstance(item, Exception):
                raise item
            return item
        if self._on_exhausted == "hang":
            await asyncio.sleep(3600)
        self._stop.set()
        await asyncio.sleep(0.05)
        return ""


def test_stream_client_subscribes_handles_last_match_and_backfills_gap():
    stop = asyncio.Event()
    ws_lines = _load_ws_fixture_lines()
    rest_body = _load_rest_fixture_bytes()
    sockets: list[_ScriptedWebSocket] = []

    @contextlib.asynccontextmanager
    async def fake_ws_connect(_url: str):
        ws = _ScriptedWebSocket(ws_lines, on_exhausted="stop", stop_event=stop)
        sockets.append(ws)
        yield ws

    rest_client = make_rest_client(
        min_interval=0.0,
        opener=lambda _req, timeout=30.0: _FakeHttpResponse(rest_body),
        sleep=lambda _: None,
    )
    emitted: list[dict[str, Any]] = []
    backfills: list[tuple[str, int, int, int]] = []

    client = CoinbaseStreamClient(
        ("BTC-USD", "ETH-USD"),
        rest_client=rest_client,
        ws_connect=fake_ws_connect,
    )
    stats = asyncio.run(
        client.run(
            emitted.append,
            stop_event=stop,
            on_backfill_complete=lambda p, lo, hi, n: backfills.append((p, lo, hi, n)),
        )
    )

    assert sockets[0].sent == [build_subscribe_message(("BTC-USD", "ETH-USD"))]
    btc = [(r["trade_id"], r["_source"]) for r in emitted if r["product_id"] == "BTC-USD"]
    eth = [(r["trade_id"], r["_source"]) for r in emitted if r["product_id"] == "ETH-USD"]
    assert btc == [
        (594820101, "ws"),
        (594820102, "ws"),
        (594820103, "rest"),
        (594820104, "rest"),
        (594820105, "rest"),
        (594820106, "ws"),
    ]
    assert eth == [(481203400, "ws"), (481203401, "ws")]
    assert backfills == [("BTC-USD", 594820103, 594820105, 3)]
    assert stats.ws_messages == 7
    assert stats.ws_trades == 5
    assert stats.rest_trades == 3
    assert stats.gaps == 1


def test_stream_client_watchdog_reconnect_backoff_and_rest_retry_safety():
    stop = asyncio.Event()
    ws_lines = _load_ws_fixture_lines()
    rest_body = _load_rest_fixture_bytes()
    recorded_delays: list[float] = []
    connect_calls = 0
    rest_calls = 0

    @contextlib.asynccontextmanager
    async def scripted_ws_connect(_url: str):
        nonlocal connect_calls
        connect_calls += 1
        if connect_calls in (1, 2):
            raise ConnectionError("simulated handshake failure")
        if connect_calls == 3:
            # Deliver up to trade 594820102, then hang silent to trip the watchdog.
            yield _ScriptedWebSocket(ws_lines[:5], on_exhausted="hang", stop_event=stop)
            return
        if connect_calls == 4:
            # Send trade 594820106 (triggers REST backfill, which will fail once).
            yield _ScriptedWebSocket([ws_lines[0], ws_lines[5]], on_exhausted="hang", stop_event=stop)
            return
        yield _ScriptedWebSocket([ws_lines[0], ws_lines[5]], on_exhausted="stop", stop_event=stop)

    def flaky_rest_opener(_req: Any, timeout: float = 30.0) -> _FakeHttpResponse:
        del timeout
        nonlocal rest_calls
        rest_calls += 1
        if rest_calls == 1:
            raise HttpError("simulated REST outage")
        return _FakeHttpResponse(rest_body)

    async def record_backoff(delay: float, _stop: asyncio.Event) -> None:
        recorded_delays.append(delay)

    rest_client = make_rest_client(
        min_interval=0.0,
        retries=0,
        opener=flaky_rest_opener,
        sleep=lambda _: None,
    )
    emitted: list[dict[str, Any]] = []
    client = CoinbaseStreamClient(
        ("BTC-USD", "ETH-USD"),
        rest_client=rest_client,
        watchdog_timeout=0.04,
        backoff_base=1.0,
        backoff_max=30.0,
        backoff_jitter=0.0,
        ws_connect=scripted_ws_connect,
        wait_backoff=record_backoff,
    )
    asyncio.run(client.run(emitted.append, stop_event=stop))

    # Calls 1 & 2 failed before any frame -> 1.0s, 2.0s.
    # Call 3 received frames (attempt reset to 0), then watchdog timed out -> 1.0s.
    # Call 4 received frame (attempt reset to 0), REST backfill failed -> 1.0s, watermark kept at 102!
    # Call 5 retried REST backfill 103..105 and emitted 106!
    assert recorded_delays == [1.0, 2.0, 1.0, 1.0]
    btc_ids = [r["trade_id"] for r in emitted if r["product_id"] == "BTC-USD"]
    assert btc_ids == [594820101, 594820102, 594820103, 594820104, 594820105, 594820106]


@pytest.mark.integration
def test_live_coinbase_rest_and_ws_smoke():
    client = make_rest_client()
    resp = client.get_json("https://api.exchange.coinbase.com/products/BTC-USD/trades?limit=5")
    assert isinstance(resp.payload, list) and len(resp.payload) == 5
    normalised = [normalize_rest_trade(item, "BTC-USD") for item in resp.payload]
    assert all(isinstance(r["price"], str) and isinstance(r["size"], str) for r in normalised)

    stop = asyncio.Event()
    received: list[dict[str, Any]] = []
    ws_client = CoinbaseStreamClient(("BTC-USD",), rest_client=client)

    async def _run_briefly() -> None:
        async def _timer() -> None:
            await asyncio.sleep(3.0)
            stop.set()

        timer = asyncio.create_task(_timer())
        try:
            await ws_client.run(received.append, stop_event=stop)
        finally:
            timer.cancel()
            with contextlib.suppress(BaseException):
                await timer

    asyncio.run(_run_briefly())
    assert ws_client.stats.ws_messages >= 1
    assert len(received) >= 1


def _rest_opener(calls: list[int], *, fail_from: int | None = None, missing: frozenset[int] = frozenset()):
    """Serve consecutive ids below `after`, reusing the real fixture trade as the record body."""
    template = json.loads(_load_rest_fixture_bytes().decode("utf-8"))[0]

    def opener(request: Any, timeout: float = 30.0) -> _FakeHttpResponse:
        del timeout
        query = dict(part.split("=") for part in request.full_url.split("?")[1].split("&"))
        after, limit = int(query["after"]), int(query["limit"])
        calls.append(after)
        if fail_from is not None and after > fail_from:
            return _FakeHttpResponse(b"[]")
        ids = [i for i in range(after - 1, after - 1 - limit, -1) if i not in missing]
        return _FakeHttpResponse(json.dumps([dict(template, trade_id=i) for i in ids]).encode())

    return opener


def test_backfill_chunks_cover_range_oldest_first():
    assert list(coinbase.backfill_chunks(1, 25, 10)) == [(1, 10), (11, 20), (21, 25)]
    assert list(coinbase.backfill_chunks(7, 7, 10)) == [(7, 7)]


def test_incomplete_rest_backfill_raises_instead_of_skipping():
    client = make_rest_client(
        min_interval=0.0, opener=_rest_opener([], missing=frozenset({105})), sleep=lambda _: None
    )
    with pytest.raises(CoinbaseStreamError, match="got 9 of 10"):
        fetch_rest_backfill(client, "BTC-USD", 101, 110)


def test_long_backfill_is_chunked_and_keeps_progress_when_interrupted(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(coinbase, "BACKFILL_CHUNK_TRADES", 10)
    match = json.loads(next(x for x in _load_ws_fixture_lines() if '"match"' in x and "BTC-USD" in x))
    frame = json.dumps(dict(match, trade_id=131))
    emitted: list[int] = []

    def build(opener: Any, state: dict[str, int]) -> CoinbaseStreamClient:
        return CoinbaseStreamClient(
            ("BTC-USD",),
            rest_client=make_rest_client(min_interval=0.0, opener=opener, sleep=lambda _: None),
            gap_tracker=coinbase.GapTracker(state),
        )

    # ids 101..130 are missing; the third chunk (121..130) fails
    client = build(_rest_opener([], fail_from=121), {"BTC-USD": 100})
    with pytest.raises(CoinbaseStreamError, match="incomplete"):
        asyncio.run(client._handle_frame(frame, lambda r: emitted.append(r["trade_id"]), None))
    assert emitted == list(range(101, 121))
    assert client.gap_tracker.last_trade_id("BTC-USD") == 120

    resumed = build(_rest_opener([]), client.gap_tracker.snapshot())
    asyncio.run(resumed._handle_frame(frame, lambda r: emitted.append(r["trade_id"]), None))
    assert emitted == list(range(101, 132))


def test_shutdown_during_backfill_stops_between_chunks_without_losing_trades(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(coinbase, "BACKFILL_CHUNK_TRADES", 10)
    match = json.loads(next(x for x in _load_ws_fixture_lines() if '"match"' in x and "BTC-USD" in x))
    frame = json.dumps(dict(match, trade_id=131))
    emitted: list[int] = []

    def build(state: dict[str, int]) -> CoinbaseStreamClient:
        return CoinbaseStreamClient(
            ("BTC-USD",),
            rest_client=make_rest_client(min_interval=0.0, opener=_rest_opener([]), sleep=lambda _: None),
            gap_tracker=coinbase.GapTracker(state),
        )

    async def stop_after_first_chunk(client: CoinbaseStreamClient) -> None:
        stop = asyncio.Event()
        await client._handle_frame(
            frame, lambda r: emitted.append(r["trade_id"]), lambda *_: stop.set(), stop
        )

    client = build({"BTC-USD": 100})
    asyncio.run(stop_after_first_chunk(client))
    assert emitted == list(range(101, 111))
    assert client.gap_tracker.last_trade_id("BTC-USD") == 110

    resumed = build(client.gap_tracker.snapshot())
    asyncio.run(resumed._handle_frame(frame, lambda r: emitted.append(r["trade_id"]), None))
    assert emitted == list(range(101, 132))
