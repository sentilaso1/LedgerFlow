"""Unit tests for ClickHouseClient using fake urllib openers (no network)."""

from __future__ import annotations

import io
import json
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest

from ledgerflow.serving.client import (
    ClickHouseClient,
    ClickHouseError,
    ClickHouseSettings,
    load_clickhouse_settings,
)


class _FakeResponse:
    def __init__(self, body: bytes, headers: dict[str, str] | None = None) -> None:
        self._body = body
        self.headers = headers or {}

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> _FakeResponse:
        return self

    def __exit__(self, *_: Any) -> None:
        return None


def test_settings_repr_hides_password_and_env_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = ClickHouseSettings(password="super-secret-pw")
    assert "super-secret-pw" not in repr(cfg)

    env_file = tmp_path / "sample.env"
    env_file.write_text(
        "CLICKHOUSE_HOST=10.0.0.5\n"
        "CLICKHOUSE_HTTP_PORT=18123\n"
        "CLICKHOUSE_USER=file_user\n"
        "CLICKHOUSE_PASSWORD=file_pw\n",
        encoding="utf-8",
    )
    monkeypatch.delenv("CLICKHOUSE_HOST", raising=False)
    monkeypatch.delenv("CLICKHOUSE_HTTP_PORT", raising=False)
    monkeypatch.setenv("CLICKHOUSE_USER", "env_user")
    monkeypatch.delenv("CLICKHOUSE_PASSWORD", raising=False)

    loaded = load_clickhouse_settings(env_file)
    assert loaded.host == "10.0.0.5"
    assert loaded.port == 18123
    assert loaded.user == "env_user"
    assert loaded.password == "file_pw"


def test_client_sends_credentials_in_headers_only_and_parses_strings() -> None:
    seen: list[urllib.request.Request] = []

    def opener(request: urllib.request.Request, timeout: float = 0) -> _FakeResponse:
        assert timeout == 15.0
        seen.append(request)
        row = ["BTC-USD", "999999999999999999", "123.45000000", None, "\u1d3a\u1d41\u1d38\u1d38"]
        payload = json.dumps({"data": [row]})
        summary = json.dumps({"read_rows": "42", "read_bytes": "4096", "hostname": "ch"})
        return _FakeResponse(payload.encode("utf-8"), {"X-ClickHouse-Summary": summary})

    settings = ClickHouseSettings(host="127.0.0.1", port=8123, user="u_admin", password="pw_secret")
    client = ClickHouseClient(settings, timeout=15.0, opener=opener)

    rows, counters = client.query_with_summary(
        "SELECT * FROM serving.sec_facts_as_of(as_of = {d:Date})",
        settings={"max_threads": 2},
        params={"d": "2019-03-31"},
    )
    assert rows == [["BTC-USD", "999999999999999999", "123.45000000", None, None]]
    assert all(isinstance(cell, str) or cell is None for cell in rows[0])
    assert counters == {"read_rows": 42, "read_bytes": 4096}

    req = seen[0]
    assert "u_admin" not in req.full_url
    assert "pw_secret" not in req.full_url
    headers = {k.lower(): v for k, v in req.header_items()}
    assert headers["x-clickhouse-user"] == "u_admin"
    assert headers["x-clickhouse-key"] == "pw_secret"

    qs = parse_qs(urlsplit(req.full_url).query)
    assert qs["wait_end_of_query"] == ["1"]
    assert qs["max_threads"] == ["2"]
    assert qs["param_d"] == ["2019-03-31"]
    assert qs["default_format"] == ["JSONCompactStrings"]
    assert qs["output_format_json_quote_64bit_integers"] == ["1"]


def test_client_rejects_credentials_in_url_settings() -> None:
    client = ClickHouseClient(ClickHouseSettings(), opener=lambda *_a, **_k: _FakeResponse(b"{}"))
    for forbidden in ({"password": "x"}, {"user": "x"}, {"PASSWORD": "x"}):
        with pytest.raises(ValueError, match="headers"):
            client.execute("SELECT 1", settings=forbidden)


def test_secret_statements_disable_query_log_and_scrub_error_messages() -> None:
    captured_urls: list[str] = []
    secret_sql = "CREATE DATABASE lake ENGINE = DataLakeCatalog('http://x', 'ak_123', 'sk_top_secret')"

    def failing_opener(request: urllib.request.Request, timeout: float = 0) -> _FakeResponse:
        del timeout
        captured_urls.append(request.full_url)
        server_err = f"Code: 62. DB::Exception: Syntax error near {secret_sql}".encode("utf-8")
        raise urllib.error.HTTPError(request.full_url, 400, "Bad Request", {}, io.BytesIO(server_err))

    client = ClickHouseClient(ClickHouseSettings(), opener=failing_opener)
    with pytest.raises(ClickHouseError) as exc_info:
        client.execute(secret_sql, {"allow_database_iceberg": 1}, secret=True)

    msg = str(exc_info.value)
    assert "code 62" in msg
    assert "sk_top_secret" not in msg
    assert "ak_123" not in msg
    assert "DataLakeCatalog" not in msg

    qs = parse_qs(urlsplit(captured_urls[0]).query)
    assert qs["log_queries"] == ["0"]
    assert qs["allow_database_iceberg"] == ["1"]


def test_non_secret_errors_and_network_errors_surface_cleanly() -> None:
    def http_err_opener(request: urllib.request.Request, timeout: float = 0) -> _FakeResponse:
        del timeout
        body = io.BytesIO(b"Code: 60. DB::Exception: Table serving.missing does not exist.")
        raise urllib.error.HTTPError(request.full_url, 404, "Not Found", {}, body)

    client = ClickHouseClient(ClickHouseSettings(), opener=http_err_opener)
    with pytest.raises(ClickHouseError, match="Table serving.missing does not exist"):
        client.query("SELECT * FROM serving.missing")

    def net_err_opener(request: urllib.request.Request, timeout: float = 0) -> _FakeResponse:
        del request, timeout
        raise urllib.error.URLError("connection refused")

    unreachable = ClickHouseClient(ClickHouseSettings(), opener=net_err_opener)
    with pytest.raises(ClickHouseError, match="cannot reach ClickHouse at 127.0.0.1:8123"):
        unreachable.execute("SELECT 1", secret=True)

    bad_json = ClickHouseClient(
        ClickHouseSettings(), opener=lambda *_a, **_k: _FakeResponse(b"not-json")
    )
    with pytest.raises(ClickHouseError, match="not a JSONCompactStrings result"):
        bad_json.query("SELECT 1")
