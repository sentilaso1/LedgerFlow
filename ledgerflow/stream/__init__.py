"""Real-time Coinbase market trade streaming with REST gap backfill."""

import os
from dataclasses import dataclass
from pathlib import Path

from ledgerflow.ingest import USER_AGENT, load_env_file

DEFAULT_PRODUCTS: tuple[str, ...] = ("BTC-USD", "ETH-USD")
DEFAULT_KAFKA_BOOTSTRAP = "localhost:19092"
DEFAULT_KAFKA_TOPIC = "coinbase.matches"
DEFAULT_STATE_FILE = Path("data/stream/producer_state.json")
# Measured ~1.5M trades per 21 h across BTC-USD + ETH-USD; the backfill runs in bounded chunks.
DEFAULT_MAX_BACKFILL_TRADES = 50_000_000  # a capped backfill leaves a permanent hole, so keep this generous

__all__ = [
    "DEFAULT_KAFKA_BOOTSTRAP",
    "DEFAULT_KAFKA_TOPIC",
    "DEFAULT_MAX_BACKFILL_TRADES",
    "DEFAULT_PRODUCTS",
    "DEFAULT_STATE_FILE",
    "StreamSettings",
    "USER_AGENT",
    "load_stream_settings",
    "parse_products",
]


def parse_products(raw: str) -> tuple[str, ...]:
    """Parse a comma-separated product list (e.g. `'BTC-USD,ETH-USD'`) into unique IDs."""
    seen: dict[str, None] = {}
    for item in raw.split(","):
        product = item.strip().upper()
        if not product:
            continue
        base, sep, quote = product.partition("-")
        if not sep or not base.isalnum() or not quote.isalnum():
            raise ValueError(f"invalid Coinbase product_id {item.strip()!r}")
        seen.setdefault(product, None)
    if not seen:
        raise ValueError("at least one Coinbase product_id is required")
    return tuple(seen)


@dataclass(frozen=True)
class StreamSettings:
    kafka_bootstrap: str
    kafka_topic: str
    products: tuple[str, ...]
    state_file: Path
    max_backfill_trades: int


def load_stream_settings(env_file: Path = Path(".env")) -> StreamSettings:
    """Resolve streaming settings: real environment variables win over `.env`, then defaults."""
    file_values = load_env_file(env_file)

    def get(key: str, default: str) -> str:
        val = os.environ.get(key)
        if val is not None and val.strip():
            return val.strip()
        fval = file_values.get(key)
        if fval is not None and fval.strip():
            return fval.strip()
        return default

    max_backfill_raw = get("COINBASE_MAX_BACKFILL_TRADES", str(DEFAULT_MAX_BACKFILL_TRADES))
    try:
        max_backfill = int(max_backfill_raw)
    except ValueError as exc:
        raise ValueError(f"invalid COINBASE_MAX_BACKFILL_TRADES {max_backfill_raw!r}") from exc
    if max_backfill < 0:
        raise ValueError("COINBASE_MAX_BACKFILL_TRADES must be >= 0")

    return StreamSettings(
        kafka_bootstrap=get("KAFKA_BOOTSTRAP", DEFAULT_KAFKA_BOOTSTRAP),
        kafka_topic=get("KAFKA_TOPIC", DEFAULT_KAFKA_TOPIC),
        products=parse_products(get("COINBASE_PRODUCTS", ",".join(DEFAULT_PRODUCTS))),
        state_file=Path(get("COINBASE_STATE_FILE", str(DEFAULT_STATE_FILE))),
        max_backfill_trades=max_backfill,
    )
