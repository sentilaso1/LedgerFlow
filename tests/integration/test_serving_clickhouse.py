"""Integration tests of the ClickHouse serving SQL on a real server: engines, views, colour switch, and the BI user."""

from __future__ import annotations

import contextlib
import time
from collections.abc import Iterator
from decimal import Decimal
from pathlib import Path

import pytest

from ledgerflow.serving import schema
from ledgerflow.serving.build import METRIC_YEAR_SLICES, create_colour, live_colour, switch_views
from ledgerflow.serving.client import ClickHouseClient, ClickHouseError, ClickHouseSettings

pytestmark = pytest.mark.integration

IMAGE = "clickhouse/clickhouse-server:26.8.79.8"
CONFIG = Path(__file__).resolve().parents[2] / "infra" / "clickhouse"
COLOUR, OTHER = schema.COLOURS

TRADE_COLUMNS = "product_id, trade_id, trade_time, price, size, notional, side, taker_side, source, ingested_at"
# Trade 12 is written before 11, so open and close must follow the trade id and not the insert order.
TRADES = [
    ("BTC-USD", 10, "2026-12-29 12:00:01", "100.00000001", "1.5", "buy"),
    ("BTC-USD", 12, "2026-12-29 12:00:59", "99.5", "0.25", "sell"),
    ("BTC-USD", 11, "2026-12-29 12:00:30", "101", "0.25", "buy"),
    ("BTC-USD", 13, "2026-12-29 12:01:00", "102", "1", "sell"),
]

FACT_COLUMNS = (
    "metric, cik, concept, unit, period_start, period_end, duration_days, value, version_no, priority, known_from, known_to, first_accn"
)
# Company 1 first reported a profit of 100 and restated it to 80 a year later. Company 2 never changed.
FACTS = [
    ("1", "'2023-01-01'", "2023-12-31", 364, "100.5", 1, "2024-02-15", "'2025-02-20'"),
    ("1", "'2023-01-01'", "2023-12-31", 364, "80.25", 2, "2025-02-20", "NULL"),
    ("2", "'2023-01-01'", "2023-12-31", 364, "7", 1, "2024-03-01", "NULL"),
    ("2", "NULL", "2023-12-31", None, "55", 1, "2024-03-01", "NULL"),
]


def _connect(host: str, port: int, user: str, password: str) -> ClickHouseClient:
    return ClickHouseClient(ClickHouseSettings(host=host, port=port, user=user, password=password), timeout=60.0)


def _wait_for_clickhouse(client: ClickHouseClient, timeout_s: float = 90.0) -> None:
    deadline = time.monotonic() + timeout_s
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            client.query("SELECT 1")
            return
        except (ClickHouseError, OSError) as exc:
            last_err = exc
            time.sleep(0.5)
    raise RuntimeError(f"{IMAGE} did not accept queries within {timeout_s}s: {last_err}")


@pytest.fixture(scope="module")
def clients() -> Iterator[tuple[ClickHouseClient, ClickHouseClient]]:
    """(owner, read-only `bi` user) of a fresh server with the project's own configuration files."""
    pytest.importorskip("testcontainers")
    from testcontainers.core.container import DockerContainer

    container = (
        DockerContainer(IMAGE)
        .with_env("CLICKHOUSE_USER", "ledgerflow")
        .with_env("CLICKHOUSE_PASSWORD", "test-owner")
        .with_env("CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT", "1")
        .with_env("CLICKHOUSE_BI_PASSWORD", "test-bi")
        .with_exposed_ports(8123)
        .with_kwargs(mem_limit="2g")
    )
    for part in ("config.d/low-memory.xml", "users.d/bi.xml"):
        container.with_volume_mapping(str(CONFIG / part), f"/etc/clickhouse-server/{part}", "ro")
    try:
        container.start()
    except Exception as exc:
        with contextlib.suppress(Exception):
            container.stop()
        pytest.skip(f"Docker unavailable for {IMAGE}: {exc}")
    try:
        host, port = container.get_container_host_ip(), int(container.get_exposed_port(8123))
        host = "127.0.0.1" if host == "localhost" else host
        owner = _connect(host, port, "ledgerflow", "test-owner")
        _wait_for_clickhouse(owner)
        yield owner, _connect(host, port, "bi", "test-bi")
    finally:
        with contextlib.suppress(Exception):
            container.stop()


@pytest.fixture()
def owner(clients: tuple[ClickHouseClient, ClickHouseClient]) -> ClickHouseClient:
    """The owner with an empty first colour."""
    create_colour(clients[0], COLOUR)
    return clients[0]


def insert_trades(client: ClickHouseClient, db: str = COLOUR) -> None:
    values = ", ".join(
        f"('{product}', {trade_id}, '{at}', '{price}', '{size}', '{Decimal(price) * Decimal(size)}', "
        f"'{'sell' if taker == 'buy' else 'buy'}', '{taker}', 'ws', '2026-12-29 12:05:00')"
        for product, trade_id, at, price, size, taker in TRADES
    )
    client.execute(f"INSERT INTO {db}.trades ({TRADE_COLUMNS}) VALUES {values}")


def insert_facts(client: ClickHouseClient) -> None:
    """The versioned facts, then the derived tables with the project's own load statements."""
    values = ", ".join(
        f"('{'net_income' if days else 'total_assets'}', '{cik}', '{'NetIncomeLoss' if days else 'Assets'}', 'USD', {start}, '{end}', "
        f"{days or 'NULL'}, '{value}', {version}, 1, '{known_from}', {known_to}, 'a-{cik}-{version}')"
        for cik, start, end, days, value, version, known_from, known_to in FACTS
    )
    client.execute(f"INSERT INTO {COLOUR}.sec_facts ({FACT_COLUMNS}) VALUES {values}")
    load = schema.load_statements(schema.LOAD_FILE)
    client.execute(schema.render(load["sec_facts_latest"], db=COLOUR))
    for index in range(METRIC_YEAR_SLICES):
        client.execute(schema.render(load["sec_metric_year"], db=COLOUR, slices=METRIC_YEAR_SLICES, slice=index))


def decimals(row: list[str | None]) -> list[Decimal]:
    return [Decimal(str(value)) for value in row]


def read_as_bi(client: ClickHouseClient, sql: str) -> str:
    """Plain text result: a read-only user may not even choose the output format that `query` asks for."""
    return client._request(sql, None, None, False)[0].decode("utf-8").strip()


def test_create_colour_builds_every_object_and_empties_a_used_colour(owner: ClickHouseClient) -> None:
    insert_trades(owner)
    create_colour(owner, COLOUR)

    names = {row[0] for row in owner.query(f"SELECT name FROM system.tables WHERE database = '{COLOUR}'")}
    expected = set(schema.load_statements(schema.TABLES_FILE)) | set(schema.load_statements(schema.DICTIONARIES_FILE))
    assert names == expected
    assert owner.query(f"SELECT (SELECT count() FROM {COLOUR}.trades), (SELECT count() FROM {COLOUR}.bars_1m)") == [["0", "0"]]


def test_minute_bars_are_exact_and_follow_the_trade_id(owner: ClickHouseClient) -> None:
    insert_trades(owner)
    switch_views(owner, COLOUR)

    rows = owner.query(
        "SELECT open, high, low, close, volume, notional, buy_volume, sell_volume, trade_count, first_trade_id, last_trade_id "
        "FROM serving.bars_1m ORDER BY bar_minute"
    )
    assert len(rows) == 2, "12:00:59 and 12:01:00 belong to different bars"
    notional = sum(Decimal(price) * Decimal(size) for _, _, _, price, size, _ in TRADES[:3])
    assert decimals(rows[0]) == decimals(["100.00000001", "101", "99.5", "99.5", "2", str(notional), "1.75", "0.25", "3", "10", "12"])
    assert decimals(rows[1]) == decimals(["102", "102", "102", "102", "1", "102", "0", "1", "1", "13", "13"])


def test_a_repeated_insert_is_removed_from_trades_but_counted_twice_in_bars(owner: ClickHouseClient) -> None:
    """The known trap of materialized views, and the reason why a rebuild loads an empty colour exactly once."""
    insert_trades(owner)
    insert_trades(owner)

    assert owner.query(f"SELECT count() FROM {COLOUR}.trades FINAL") == [["4"]]
    assert owner.query(f"SELECT sum(trade_count) FROM {COLOUR}.bars_1m_v") == [["8"]]


def test_versions_answer_both_what_is_known_now_and_what_was_known_then(owner: ClickHouseClient) -> None:
    insert_facts(owner)
    switch_views(owner, COLOUR)

    latest = owner.query("SELECT cik, metric, value, version_no, period_start FROM serving.sec_facts_latest ORDER BY cik, metric")
    assert [(r[0], r[1], Decimal(str(r[2])), r[3], r[4]) for r in latest] == [
        ("1", "net_income", Decimal("80.25"), "2", "2023-01-01"),
        ("2", "net_income", Decimal("7"), "1", "2023-01-01"),
        ("2", "total_assets", Decimal("55"), "1", None),
    ]
    assert owner.query("SELECT count() FROM serving.sec_facts") == [["4"]]

    def profit_on(day: str) -> list[Decimal]:
        rows = owner.query(
            f"SELECT value FROM serving.sec_facts_as_of(as_of = '{day}') WHERE cik = '1' AND metric = 'net_income'"
        )
        return [Decimal(str(row[0])) for row in rows]

    assert profit_on("2024-02-14") == [], "the report was not filed yet"
    assert profit_on("2024-02-15") == [Decimal("100.5")]
    assert profit_on("2025-02-19") == [Decimal("100.5")]
    assert profit_on("2025-02-20") == [Decimal("80.25")], "the day of the restatement shows one value, not two"


def test_yearly_totals_replace_a_restated_value(owner: ClickHouseClient) -> None:
    insert_facts(owner)
    switch_views(owner, COLOUR)
    total = "SELECT fiscal_year, total_value, fact_count FROM serving.sec_metric_year WHERE metric = 'net_income'"

    before = owner.query(total)
    owner.execute(f"OPTIMIZE TABLE {COLOUR}.sec_metric_year FINAL")
    after = owner.query(total)

    assert [decimals(row) for row in before] == [decimals(["2023", "87.25", "2"])]
    assert after == before, "a merge must not change the answer"
    assert owner.query(f"SELECT count() FROM {COLOUR}.sec_metric_year") == [["2"]], "the merge drops the cancelled pair"


def test_views_move_between_colours_and_bi_can_only_read_them(clients: tuple[ClickHouseClient, ClickHouseClient]) -> None:
    owner, bi = clients
    owner.execute("DROP DATABASE IF EXISTS serving SYNC")
    for colour in schema.COLOURS:
        create_colour(owner, colour)
    insert_trades(owner, OTHER)

    assert live_colour(owner) is None
    switch_views(owner, COLOUR)
    assert live_colour(owner) == COLOUR
    assert read_as_bi(bi, "SELECT count() FROM serving.trades") == "0"
    switch_views(owner, OTHER)
    assert live_colour(owner) == OTHER
    assert read_as_bi(bi, "SELECT count() FROM serving.trades") == "4"

    for forbidden in (
        f"SELECT count() FROM {OTHER}.trades",
        f"INSERT INTO {OTHER}.institution_dim (cert, name, state) VALUES (1, 'x', 'NY')",
        "DROP VIEW serving.trades",
    ):
        with pytest.raises(ClickHouseError, match=r"ACCESS_DENIED|READONLY"):
            read_as_bi(bi, forbidden)


def test_a_missing_value_fails_the_load_instead_of_becoming_a_default(owner: ClickHouseClient) -> None:
    statement = f"INSERT INTO {COLOUR}.company_dim (cik, name, primary_ticker, sic_division) SELECT '1', CAST(NULL AS Nullable(String)), '', ''"

    with pytest.raises(ClickHouseError, match="NULL"):
        owner.execute(statement, {"insert_null_as_default": 0})
    assert owner.query(f"SELECT count() FROM {COLOUR}.company_dim") == [["0"]]


def test_deleting_a_wrongly_loaded_trade_does_not_repair_its_bar(owner: ClickHouseClient) -> None:
    """Why a wrong load is repaired with a rebuild: a delete reaches the trades, not the states built from them."""
    insert_trades(owner)
    right = owner.query(f"SELECT * FROM {COLOUR}.bars_1m_v ORDER BY bar_minute")
    owner.execute(
        f"INSERT INTO {COLOUR}.trades ({TRADE_COLUMNS}) VALUES "
        "('BTC-USD', 99, '2026-12-29 12:00:45', '9999', '1', '9999', 'sell', 'buy', 'ws', '2026-12-29 12:05:00')"
    )
    wrong = owner.query(f"SELECT * FROM {COLOUR}.bars_1m_v ORDER BY bar_minute")
    assert wrong != right

    owner.execute(f"DELETE FROM {COLOUR}.trades WHERE product_id = 'BTC-USD' AND trade_id = 99")
    assert owner.query(f"SELECT count(), max(price) FROM {COLOUR}.trades")[0] == ["4", "102"]
    assert owner.query(f"SELECT * FROM {COLOUR}.bars_1m_v ORDER BY bar_minute") == wrong

    create_colour(owner, COLOUR)
    insert_trades(owner)
    assert owner.query(f"SELECT * FROM {COLOUR}.bars_1m_v ORDER BY bar_minute") == right


def test_facts_refuse_a_lightweight_delete(owner: ClickHouseClient) -> None:
    """`sec_facts` keeps every version and has a projection: the server refuses the delete and no version is lost."""
    insert_facts(owner)
    with pytest.raises(ClickHouseError, match="(?i)projection"):
        owner.execute(f"DELETE FROM {COLOUR}.sec_facts WHERE version_no = 1")
    assert owner.query(f"SELECT count() FROM {COLOUR}.sec_facts")[0] == [str(len(FACTS))]
