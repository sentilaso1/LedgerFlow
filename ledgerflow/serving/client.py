"""Minimal ClickHouse HTTP client on urllib. Values come back as strings, never as floats."""

from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from ledgerflow.ingest import load_env_file

_CODE_RE = re.compile(r"Code: (\d+)")
_NULL_GLYPH = "\u1d3a\u1d41\u1d38\u1d38"
_FORBIDDEN_URL_SETTINGS = frozenset({"user", "password"})


class ClickHouseError(RuntimeError):
    """A statement failed or the server could not be reached."""


@dataclass(frozen=True)
class ClickHouseSettings:
    host: str = "127.0.0.1"
    port: int = 8123
    user: str = "ledgerflow"
    password: str = field(default="ledgerflow-dev-ch", repr=False)


def load_clickhouse_settings(env_file: Path = Path(".env")) -> ClickHouseSettings:
    """Real environment variables win over `.env`, which wins over the dev defaults."""
    file_values = load_env_file(env_file)

    def get(key: str, default: str) -> str:
        return os.environ.get(key) or file_values.get(key) or default

    return ClickHouseSettings(
        # 127.0.0.1, not localhost: port is published on IPv4 only and Windows tries ::1 first (~2 s lost).
        host=get("CLICKHOUSE_HOST", "127.0.0.1"),
        port=int(get("CLICKHOUSE_HTTP_PORT", "8123")),
        user=get("CLICKHOUSE_USER", "ledgerflow"),
        password=get("CLICKHOUSE_PASSWORD", "ledgerflow-dev-ch"),
    )


class ClickHouseClient:
    """Sessionless client: every statement carries its own settings as URL parameters."""

    def __init__(
        self,
        settings: ClickHouseSettings,
        *,
        timeout: float = 3600.0,
        opener: Callable[..., Any] = urllib.request.urlopen,
    ) -> None:
        self.settings = settings
        self._timeout = timeout
        self._opener = opener

    def _request(
        self,
        sql: str,
        settings: Mapping[str, Any] | None,
        params: Mapping[str, Any] | None,
        secret: bool,
    ) -> tuple[bytes, dict[str, int]]:
        if settings and (_FORBIDDEN_URL_SETTINGS & {key.lower() for key in settings}):
            raise ValueError("credentials must go in X-ClickHouse-* headers, never in URL settings")
        query: dict[str, Any] = {"wait_end_of_query": 1, **(settings or {})}
        if secret:
            query["log_queries"] = 0
        query.update({f"param_{name}": str(value) for name, value in (params or {}).items()})
        request = urllib.request.Request(
            f"http://{self.settings.host}:{self.settings.port}/?{urlencode(query)}",
            data=sql.encode("utf-8"),
            headers={
                "X-ClickHouse-User": self.settings.user,
                "X-ClickHouse-Key": self.settings.password,
            },
            method="POST",
        )
        try:
            with self._opener(request, timeout=self._timeout) as response:
                body = response.read()
                summary = (
                    response.headers.get("X-ClickHouse-Summary")
                    or response.headers.get("x-clickhouse-summary")
                )
        except urllib.error.HTTPError as exc:
            message = exc.read().decode("utf-8", errors="replace").strip()
            if secret:
                # The server message can quote the statement, so only the error code is passed on.
                code = _CODE_RE.search(message)
                reason = f"code {code.group(1)}" if code else f"HTTP {exc.code}"
                raise ClickHouseError(f"statement with credentials failed ({reason})") from None
            raise ClickHouseError(message) from None
        except (urllib.error.URLError, OSError) as exc:
            where = f"{self.settings.host}:{self.settings.port}"
            raise ClickHouseError(f"cannot reach ClickHouse at {where}: {exc}") from None
        raw_summary = json.loads(summary or "{}")
        counters = {key: int(val) for key, val in raw_summary.items() if str(val).isdigit()}
        return body, counters

    def execute(
        self,
        sql: str,
        settings: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
        *,
        secret: bool = False,
    ) -> dict[str, int]:
        """Run a statement and return the server's summary counters (read_rows, read_bytes, ...)."""
        return self._request(sql, settings, params, secret)[1]

    def query_with_summary(
        self,
        sql: str,
        settings: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> tuple[list[list[str | None]], dict[str, int]]:
        """Run a SELECT; rows are lists of strings (None for NULL)."""
        merged = {
            **(settings or {}),
            "default_format": "JSONCompactStrings",
            "output_format_json_quote_64bit_integers": 1,
        }
        body, counters = self._request(sql, merged, params, secret=False)
        try:
            data = json.loads(body)["data"]
        except (ValueError, KeyError, TypeError):
            raise ClickHouseError(
                "unexpected response from ClickHouse (not a JSONCompactStrings result)"
            ) from None
        rows = [
            [None if value is None or value == _NULL_GLYPH else str(value) for value in row]
            for row in data
        ]
        return rows, counters

    def query(
        self,
        sql: str,
        settings: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> list[list[str | None]]:
        """Run a SELECT and return rows of string values (None for NULL)."""
        return self.query_with_summary(sql, settings, params)[0]
