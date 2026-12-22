"""Polite JSON-over-HTTP client: gzip, fixed User-Agent, retries with exponential backoff and jitter."""

import gzip
import json
import random
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable

from ledgerflow.ingest import USER_AGENT

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class HttpError(RuntimeError):
    pass


@dataclass(frozen=True)
class Response:
    payload: Any  # parsed JSON; numbers are kept as their exact source text (str)
    gz_body: bytes  # the response body as gzip bytes (what is written to the landing zone)
    wire_bytes: int  # bytes actually downloaded


def parse_json_lexical(raw: bytes) -> Any:
    """Parse JSON keeping every number as its source text, so bronze stores exact lexical values."""
    return json.loads(raw, parse_float=str, parse_int=str)


def _retry_after_seconds(exc: urllib.error.HTTPError) -> float | None:
    value = exc.headers.get("Retry-After") if exc.headers else None
    try:
        return min(float(value), 120.0) if value else None
    except ValueError:
        return None


class JsonClient:
    def __init__(
        self,
        opener: Callable[..., Any] | None = None,
        sleep: Callable[[float], None] = time.sleep,
        retries: int = 7,
        timeout: float = 120.0,
        base_delay: float = 2.0,
        min_interval: float = 0.5,
    ):
        self._opener = opener or urllib.request.urlopen
        self._sleep = sleep
        self._retries = retries
        self._timeout = timeout
        self._base_delay = base_delay
        # The API blocks clients that burst; space request starts out across all worker threads.
        self._min_interval = min_interval
        self._pace_lock = threading.Lock()
        self._next_start = 0.0

    def get_json(self, url: str) -> Response:
        return self._get(url, "application/json", parse_json_lexical)

    def get_text(self, url: str, accept: str = "*/*") -> Response:
        return self._get(url, accept, lambda raw: raw.decode("utf-8-sig"))

    def _get(self, url: str, accept: str, parser: Callable[[bytes], Any]) -> Response:
        request = urllib.request.Request(
            url, headers={"Accept-Encoding": "gzip", "Accept": accept, "User-Agent": USER_AGENT}
        )
        last_error: Exception | None = None
        retry_after: float | None = None
        for attempt in range(self._retries + 1):
            try:
                return self._fetch_once(request, parser)
            except urllib.error.HTTPError as exc:
                if exc.code not in RETRYABLE_STATUS:
                    raise HttpError(f"GET {url} -> HTTP {exc.code}") from exc
                last_error = exc
                retry_after = _retry_after_seconds(exc)
            except (
                urllib.error.URLError,
                TimeoutError,
                ConnectionError,
                json.JSONDecodeError,
                UnicodeDecodeError,
                gzip.BadGzipFile,
                EOFError,
            ) as exc:
                last_error = exc
            if attempt < self._retries:
                delay = self._base_delay * 2**attempt * (0.5 + random.random())
                self._sleep(max(delay, retry_after or 0.0))
                retry_after = None
        raise HttpError(f"GET {url} failed after {self._retries + 1} attempts: {last_error!r}")

    def _pace(self) -> None:
        with self._pace_lock:
            now = time.monotonic()
            wait = self._next_start - now
            self._next_start = max(now, self._next_start) + self._min_interval
        if wait > 0:
            time.sleep(wait)

    def _fetch_once(
        self, request: urllib.request.Request, parser: Callable[[bytes], Any] = parse_json_lexical
    ) -> Response:
        self._pace()
        with self._opener(request, timeout=self._timeout) as resp:
            wire = resp.read()
            gzipped = resp.headers.get("Content-Encoding", "").lower() == "gzip"
        raw = gzip.decompress(wire) if gzipped else wire
        return Response(
            payload=parser(raw),
            gz_body=wire if gzipped else gzip.compress(raw, mtime=0),
            wire_bytes=len(wire),
        )
