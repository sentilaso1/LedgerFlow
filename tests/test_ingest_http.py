import gzip
import io
import urllib.error

import pytest

from ledgerflow.ingest import USER_AGENT
from ledgerflow.ingest.http import HttpError, JsonClient


class FakeResponse(io.BytesIO):
    def __init__(self, body: bytes, gzipped: bool):
        super().__init__(body)
        self.headers = {"Content-Encoding": "gzip"} if gzipped else {}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def make_opener(outcomes, seen):
    outcomes = list(outcomes)

    def opener(request, timeout):
        seen.append(request)
        outcome = outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return opener


def http_error(code):
    return urllib.error.HTTPError("http://x", code, "err", {}, None)


def test_gzip_response_is_parsed_and_landed_bytes_are_the_wire_bytes():
    wire = gzip.compress(b'{"n": 232953, "f": 0.4123092911110595}')
    seen = []
    client = JsonClient(opener=make_opener([FakeResponse(wire, True)], seen), sleep=lambda s: None, min_interval=0)
    resp = client.get_json("http://x")
    assert resp.payload == {"n": "232953", "f": "0.4123092911110595"}
    assert resp.gz_body == wire and resp.wire_bytes == len(wire)
    assert seen[0].get_header("User-agent") == USER_AGENT
    assert seen[0].get_header("Accept-encoding") == "gzip"


def test_plain_response_is_gzipped_for_landing():
    client = JsonClient(opener=make_opener([FakeResponse(b'{"a": 1}', False)], []), sleep=lambda s: None, min_interval=0)
    resp = client.get_json("http://x")
    assert gzip.decompress(resp.gz_body) == b'{"a": 1}'


def test_retries_with_backoff_on_429_5xx_and_connection_errors():
    sleeps, seen = [], []
    ok = FakeResponse(b"{}", False)
    outcomes = [http_error(429), http_error(503), urllib.error.URLError("reset"), ok]
    client = JsonClient(opener=make_opener(outcomes, seen), sleep=sleeps.append, base_delay=1.0, min_interval=0)
    assert client.get_json("http://x").payload == {}
    assert len(seen) == 4 and len(sleeps) == 3
    # exponential: each delay is within 0.5x..1.5x of base * 2**attempt
    for attempt, delay in enumerate(sleeps):
        assert 0.5 * 2**attempt <= delay <= 1.5 * 2**attempt


def test_non_retryable_status_fails_immediately():
    seen = []
    client = JsonClient(opener=make_opener([http_error(404)], seen), sleep=lambda s: None, min_interval=0)
    with pytest.raises(HttpError, match="HTTP 404"):
        client.get_json("http://x")
    assert len(seen) == 1


def test_gives_up_after_retries():
    seen = []
    client = JsonClient(opener=make_opener([http_error(500)] * 3, seen), sleep=lambda s: None, min_interval=0, retries=2)
    with pytest.raises(HttpError, match="3 attempts"):
        client.get_json("http://x")
    assert len(seen) == 3
