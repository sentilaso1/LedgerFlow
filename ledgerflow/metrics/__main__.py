"""CLI HTTP server for the LedgerFlow Prometheus exporter (`python -m ledgerflow.metrics`)."""

from __future__ import annotations

import argparse
import logging
import os
import signal
import sys
import threading
from pathlib import Path
from typing import Any
from wsgiref.simple_server import WSGIRequestHandler, make_server

from ledgerflow.metrics.collect import (
    DEFAULT_CACHE_TTL_SECONDS,
    LedgerFlowMetricsCollector,
    build_wsgi_app,
    render_metrics_text,
)

log = logging.getLogger("ledgerflow.metrics")

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9108


class _QuietRequestHandler(WSGIRequestHandler):
    """Suppress per-scrape access logs while logging unexpected status codes."""

    def log_message(self, fmt: str, *args: Any) -> None:
        log.debug(fmt, *args)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m ledgerflow.metrics",
        description="Serve LedgerFlow ops and streaming Prometheus metrics.",
    )
    parser.add_argument(
        "--host",
        default=os.environ.get("METRICS_HOST", DEFAULT_HOST),
        help=f"bind address (default: METRICS_HOST or {DEFAULT_HOST})",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("METRICS_PORT", str(DEFAULT_PORT))),
        help=f"bind port (default: METRICS_PORT or {DEFAULT_PORT})",
    )
    parser.add_argument(
        "--cache-ttl",
        type=float,
        default=float(os.environ.get("METRICS_CACHE_TTL_SECONDS", str(DEFAULT_CACHE_TTL_SECONDS))),
        help=f"scrape cache TTL in seconds (default: {DEFAULT_CACHE_TTL_SECONDS})",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help="path to .env file for connection defaults",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="collect once, print Prometheus exposition text to stdout, and exit",
    )
    return parser


def main(
    argv: list[str] | None = None,
    *,
    collector: LedgerFlowMetricsCollector | None = None,
) -> int:
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        if isinstance(exc.code, int):
            return exc.code
        return 0 if exc.code is None else 2

    if args.port < 1 or args.port > 65535:
        print("usage error: --port must be in 1..65535", file=sys.stderr)
        return 2
    if args.cache_ttl < 0:
        print("usage error: --cache-ttl must be >= 0", file=sys.stderr)
        return 2

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    active_collector = collector or LedgerFlowMetricsCollector.from_env(
        cache_ttl_seconds=args.cache_ttl,
        env_file=args.env_file,
    )

    if args.once:
        payload = render_metrics_text(active_collector)
        sys.stdout.write(payload.decode("utf-8"))
        sys.stdout.flush()
        return 0

    app = build_wsgi_app(active_collector)
    server = make_server(args.host, args.port, app, handler_class=_QuietRequestHandler)

    def _handle_stop(_signum: int, _frame: Any) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    for sig_name in ("SIGINT", "SIGTERM"):
        sig = getattr(signal, sig_name, None)
        if sig is not None:
            try:
                signal.signal(sig, _handle_stop)
            except (OSError, ValueError):
                continue

    log.info(
        "serving metrics on http://%s:%d/metrics (cache_ttl=%.1fs)",
        args.host,
        args.port,
        args.cache_ttl,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
