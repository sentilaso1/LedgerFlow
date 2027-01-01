"""Polite JSON-over-HTTP client: gzip, fixed User-Agent, retries with exponential backoff and jitter."""

import gzip
import hashlib
import http.client
import json
import random
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, Callable

from ledgerflow.ingest import USER_AGENT

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class HttpError(RuntimeError):
    pass


class SizeMismatchError(HttpError):
    """Downloaded byte count did not match the HTTP Content-Length header."""


@dataclass(frozen=True)
class Response:
    payload: Any  # parsed JSON; numbers are kept as their exact source text (str)
    gz_body: bytes  # the response body as gzip bytes (what is written to the landing zone)
    wire_bytes: int  # bytes actually downloaded


@dataclass(frozen=True)
class DownloadedFile:
    path: Path
    size_bytes: int
    wire_bytes: int
    sha256: str
    last_modified_ymd: str
    skipped: bool


def parse_json_lexical(raw: bytes) -> Any:
    """Parse JSON keeping every number as its source text, so bronze stores exact lexical values."""
    return json.loads(raw, parse_float=str, parse_int=str)


def sha256_file(path: Path, chunk_size: int = 4 * 1024 * 1024) -> str:
    """Compute the lowercase hex SHA-256 of a file on disk in bounded chunks."""
    hasher = hashlib.sha256()
    with path.open("rb") as fh:
        while chunk := fh.read(chunk_size):
            hasher.update(chunk)
    return hasher.hexdigest()


def _header(headers: Any, name: str) -> str | None:
    if headers is None:
        return None
    val = headers.get(name)
    if val is not None:
        return str(val)
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target and value is not None:
            return str(value)
    return None


def parse_last_modified_ymd(raw: str | None, label: str) -> str:
    """Parse an HTTP Last-Modified header into a UTC `YYYYMMDD` date string."""
    if not raw or not raw.strip():
        raise HttpError(f"{label}: missing Last-Modified header")
    try:
        dt = parsedate_to_datetime(raw.strip())
    except (TypeError, ValueError) as exc:
        raise HttpError(f"{label}: invalid Last-Modified header {raw!r}") from exc
    dt_utc = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return dt_utc.strftime("%Y%m%d")


def _parse_content_length(raw: str | None, label: str) -> int:
    if not raw or not raw.strip():
        raise HttpError(f"{label}: missing Content-Length header")
    try:
        length = int(raw.strip())
    except ValueError as exc:
        raise HttpError(f"{label}: invalid Content-Length header {raw!r}") from exc
    if length <= 0:
        raise HttpError(f"{label}: non-positive Content-Length {length}")
    return length


def stream_download(
    url: str,
    dest_for_ymd: Callable[[str], Path],
    *,
    user_agent: str,
    opener: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    retries: int = 5,
    timeout: float = 120.0,
    base_delay: float = 2.0,
    min_interval: float = 0.2,
    chunk_size: int = 1024 * 1024,
    progress_every_bytes: int = 100_000_000,
    on_progress: Callable[[int, int], None] | None = None,
) -> DownloadedFile:
    """Stream a large archive to `<dest>.part`, verify `Content-Length`, compute SHA-256, and rename."""
    open_fn = opener or urllib.request.urlopen
    request = urllib.request.Request(
        url,
        headers={
            "Accept": "application/zip, */*",
            "Accept-Encoding": "identity",
            "User-Agent": user_agent,
        },
    )
    last_error: Exception | None = None
    retry_after: float | None = None
    for attempt in range(retries + 1):
        if attempt == 0 and min_interval > 0:
            sleep(min_interval)
        try:
            with open_fn(request, timeout=timeout) as resp:
                last_modified_ymd = parse_last_modified_ymd(
                    _header(resp.headers, "Last-Modified"), f"GET {url}"
                )
                expected_size = _parse_content_length(
                    _header(resp.headers, "Content-Length"), f"GET {url}"
                )
                dest = dest_for_ymd(last_modified_ymd)
                if dest.is_file() and dest.stat().st_size == expected_size:
                    return DownloadedFile(
                        path=dest,
                        size_bytes=expected_size,
                        wire_bytes=0,
                        sha256=sha256_file(dest),
                        last_modified_ymd=last_modified_ymd,
                        skipped=True,
                    )
                dest.parent.mkdir(parents=True, exist_ok=True)
                part_path = dest.parent / f"{dest.name}.part"
                hasher = hashlib.sha256()
                downloaded = 0
                next_progress = progress_every_bytes
                try:
                    with part_path.open("wb") as fh:
                        while chunk := resp.read(chunk_size):
                            fh.write(chunk)
                            hasher.update(chunk)
                            downloaded += len(chunk)
                            if (
                                on_progress is not None
                                and progress_every_bytes > 0
                                and downloaded >= next_progress
                            ):
                                on_progress(downloaded, expected_size)
                                while next_progress <= downloaded:
                                    next_progress += progress_every_bytes
                except BaseException:
                    part_path.unlink(missing_ok=True)
                    raise
            actual_size = part_path.stat().st_size
            if actual_size != expected_size:
                part_path.unlink(missing_ok=True)
                raise SizeMismatchError(
                    f"GET {url}: size mismatch ({actual_size} bytes downloaded, "
                    f"Content-Length {expected_size})"
                )
            part_path.replace(dest)
            return DownloadedFile(
                path=dest,
                size_bytes=actual_size,
                wire_bytes=actual_size,
                sha256=hasher.hexdigest(),
                last_modified_ymd=last_modified_ymd,
                skipped=False,
            )
        except SizeMismatchError:
            raise
        except urllib.error.HTTPError as exc:
            if exc.code not in RETRYABLE_STATUS:
                raise HttpError(f"GET {url} -> HTTP {exc.code}") from exc
            last_error = exc
            retry_after = _retry_after_seconds(exc)
        except HttpError:
            raise
        except (
            urllib.error.URLError,
            TimeoutError,
            ConnectionError,
            EOFError,
            http.client.IncompleteRead,
        ) as exc:
            last_error = exc
        if attempt < retries:
            delay = base_delay * 2**attempt * (0.5 + random.random())
            sleep(max(delay, retry_after or 0.0))
            retry_after = None
    raise HttpError(f"GET {url} failed after {retries + 1} attempts: {last_error!r}")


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
        max_open: int = 4,
    ):
        self._opener = opener or urllib.request.urlopen
        self._sleep = sleep
        self._retries = retries
        self._timeout = timeout
        self._base_delay = base_delay
        # Pages and partitions are both fetched in parallel; together they never have more requests open than this.
        self._open = threading.BoundedSemaphore(max_open)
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
        with self._open:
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
