"""Unit tests for build, verify, bench, store, and CLI orchestration with in-memory fakes."""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from ledgerflow.ops.store import PublicationRecord
from ledgerflow.serving import bench, build, schema, verify
from ledgerflow.serving.__main__ import main
from ledgerflow.serving.client import ClickHouseError, ClickHouseSettings
from ledgerflow.serving.store import ServingStore

NOW = datetime(2026, 12, 29, 20, 0, 0, tzinfo=timezone.utc)
SNAPSHOTS: dict[str, int] = {
    verify.TRADES: 101,
    verify.BARS: 102,
    verify.FACTS: 103,
    verify.COMPANY_ANNUAL: 104,
    verify.COMPANIES: 105,
    verify.INSTITUTIONS: 106,
}
ROW_COUNTS: dict[str, int] = {
    verify.TRADES: 3,
    verify.BARS: 1,
    verify.FACTS: 4,
    verify.COMPANY_ANNUAL: 2,
    verify.COMPANIES: 5,
    verify.INSTITUTIONS: 7,
}
LAKE = build.LakeSettings(
    catalog_url="http://iceberg-rest:8181/v1",
    storage_endpoint="http://objectstore:8333/lakehouse",
    warehouse="s3://lakehouse/",
    access_key="ak",
    secret_key="sk",
)


class _FakeClickHouse:
    """In-memory fake tracking views, executed statements, secret flags, and canned query answers."""

    def __init__(self) -> None:
        self.settings = ClickHouseSettings(user="ch_user", password="ch_password")
        self.executed: list[tuple[str, dict[str, Any], bool]] = []
        self.views: dict[str, str] = {}
        self.table_counts: dict[str, int] = {
            "trades": ROW_COUNTS[verify.TRADES],
            "sec_facts": ROW_COUNTS[verify.FACTS],
            "sec_facts_latest": 3,
            "sec_metric_year": 4,
            "company_annual": ROW_COUNTS[verify.COMPANY_ANNUAL],
            "company_dim": ROW_COUNTS[verify.COMPANIES],
            "institution_dim": 6,
        }
        self.fail_on_view_number: int | None = None
        self._view_creates_in_batch = 0
        self.verify_mismatch = False
        self.bench_empty = False
        self.bench_mismatch = False

    def execute(
        self,
        sql: str,
        settings: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
        *,
        secret: bool = False,
    ) -> dict[str, int]:
        del params
        self.executed.append((sql, dict(settings or {}), secret))
        if sql.startswith("CREATE DATABASE IF NOT EXISTS serving"):
            self._view_creates_in_batch = 0
            return {}
        if sql.startswith("CREATE OR REPLACE VIEW serving."):
            self._view_creates_in_batch += 1
            if (
                self.fail_on_view_number is not None
                and self._view_creates_in_batch == self.fail_on_view_number
            ):
                self.fail_on_view_number = None
                raise ClickHouseError("simulated view switch failure")
            head, _, select_sql = sql.partition(" AS\n")
            view_name = head.split()[4].removeprefix("serving.")
            self.views[view_name] = select_sql
        return {}

    def query_with_summary(
        self,
        sql: str,
        settings: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> tuple[list[list[str | None]], dict[str, int]]:
        del params
        cfg = dict(settings or {})
        use_proj = cfg.get("optimize_use_projections", 1)
        use_skip = cfg.get("use_skip_indexes", 1)
        summary = {
            "read_rows": 100 if (use_proj and use_skip) else 1000,
            "read_bytes": 800 if (use_proj and use_skip) else 8000,
        }
        return self._answer(sql), summary

    def query(
        self,
        sql: str,
        settings: Mapping[str, Any] | None = None,
        params: Mapping[str, Any] | None = None,
    ) -> list[list[str | None]]:
        return self.query_with_summary(sql, settings, params)[0]

    def _answer(self, sql: str) -> list[list[str | None]]:
        if "FROM system.tables WHERE database = 'serving' AND name = 'trades'" in sql:
            return [[self.views["trades"]]] if "trades" in self.views else []
        if "SELECT name, as_select FROM system.tables WHERE database = 'serving'" in sql:
            return [[name, select_sql] for name, select_sql in sorted(self.views.items())]
        if sql.startswith("SELECT count() FROM ") and ".dict_company" in sql:
            return [[str(ROW_COUNTS[verify.COMPANIES])]]
        if sql.startswith("SELECT count() FROM ") and ".dict_institution" in sql:
            return [[str(6)]]
        if sql.startswith("SELECT count() FROM "):
            table = sql.removeprefix("SELECT count() FROM ").split(".")[1]
            return [[str(self.table_counts[table])]]

        # Parameter discovery in bench.read_parameters.
        if "minOrNull(product_id)" in sql:
            return [[None]] if self.bench_empty else [["BTC-USD"]]
        if "maxOrNull(bar_minute)" in sql:
            return [["2026-12-29"]]
        if "intDiv(minOrNull(trade_id)" in sql:
            return [["1002"]]
        if "minOrNull(trade_id)" in sql:
            return [["1002"]]
        if "minOrNull(first_accn)" in sql:
            return [["0000040545-18-000014"]]

        # Shared verification and benchmark answers.
        if "GROUP BY product_id" in sql:
            val = "999" if self.verify_mismatch else "300000"
            return [["BTC-USD", "3", "6", val]]
        if "bars_1m_v" in sql:
            return [
                [
                    "BTC-USD",
                    "2026-12-29 12:00:00",
                    "50000",
                    "50100",
                    "49900",
                    "50050",
                    "6",
                    "300000",
                    "50000",
                    "3",
                    "4",
                    "2",
                    "1001",
                    "1003",
                ]
            ]
        if "FROM serving.bars_1m WHERE product_id" in sql:
            close = "99999" if self.bench_mismatch else "50050"
            return [["2026-12-29 12:00:00", "50000", "50100", "49900", close, "6", "50000", "3"]]
        if "FROM serving.trades WHERE product_id" in sql and "trade_id =" in sql:
            return [["1002", "50000", "2", "100000"]]
        if "toDate(trade_time)" in sql:
            return [["BTC-USD", "2026-12-29", "6", "3"]]
        if "sec_facts_latest FINAL" in sql:
            return [["3", "-8484000000"]]
        if "sec_metric_year" in sql:
            return [["net_income", "USD", "2017", "-8484000000", "1"]]
        if "company_annual" in sql and "LIMIT 10" in sql:
            return [["0000040545", "GENERAL ELECTRIC CO", "120000000000"]]
        if "company_annual" in sql:
            return [["2", "120000000000", "-8484000000", "370000000000"]]
        if "2018-03-31" in sql:
            return [["NetIncomeLoss", "USD", "2017-01-01", "2017-12-31", "-5786000000", "1", "2018-02-23"]]
        if "sec_facts_as_of" in sql:
            return [
                [
                    "net_income",
                    "NetIncomeLoss",
                    "2017-01-01",
                    "2017-12-31",
                    "-8484000000",
                    "2",
                    "2019-02-26",
                ]
            ]
        if "2019-03-31" in sql:
            return [["NetIncomeLoss", "USD", "2017-01-01", "2017-12-31", "-8484000000", "2", "2019-02-26"]]
        if "FROM serving.sec_facts_latest" in sql:
            return [["NetIncomeLoss", "USD", "2017-01-01", "2017-12-31", "-8484000000"]]
        if "first_accn =" in sql and "count()" not in sql:
            return [["0000040545", "NetIncomeLoss", "2017-12-31", "-5786000000"]]
        if "metric = 'net_income'" in sql:
            return [["NetIncomeLoss", "2017-01-01", "2017-12-31", "-8484000000", "2", "2019-02-26"]]
        if "count(), sum(size)" in sql:
            return [["3", "6"]]
        if "count(), sum(value)" in sql or "count(*), sum(value)" in sql:
            return [["4", "-14270000000"]]
        raise AssertionError(f"unhandled ClickHouse SQL in fake: {sql}")


def _fake_trino(sql: str) -> list[tuple[Any, ...]]:
    if "period_end < DATE '1900-01-01'" in sql:
        return [(0,)]
    if "GROUP BY product_id" in sql:
        return [("BTC-USD", 3, Decimal("6.00000000"), Decimal("300000.0000000000000000"))]
    if "crypto_bars_1m" in sql and "FOR VERSION AS OF" in sql:
        return [
            (
                "BTC-USD",
                datetime(2026, 12, 29, 12, 0, 0),
                Decimal("50000.00000000"),
                Decimal("50100.00000000"),
                Decimal("49900.00000000"),
                Decimal("50050.00000000"),
                Decimal("6.00000000"),
                Decimal("300000.0000000000000000"),
                Decimal("50000.00000000"),
                3,
                Decimal("4.00000000"),
                Decimal("2.00000000"),
                1001,
                1003,
            )
        ]
    if "crypto_bars_1m" in sql:
        return [
            (
                datetime(2026, 12, 29, 12, 0, 0),
                Decimal("50000"),
                Decimal("50100"),
                Decimal("49900"),
                Decimal("50050"),
                Decimal("6"),
                Decimal("50000"),
                3,
            )
        ]
    if "fct_crypto_trade" in sql and "trade_id =" in sql:
        return [(1002, Decimal("50000"), Decimal("2"), Decimal("100000"))]
    if "CAST(trade_time AS date)" in sql:
        return [("BTC-USD", date(2026, 12, 29), Decimal("6"), 3)]
    if "WHERE known_to IS NULL AND duration_days BETWEEN 350 AND 380" in sql:
        return [("net_income", "USD", 2017, Decimal("-8484000000.000000"), 1)]
    if "WHERE cik = '0000040545' AND known_to IS NULL" in sql:
        return [("NetIncomeLoss", "USD", date(2017, 1, 1), date(2017, 12, 31), Decimal("-8484000000"))]
    if "WHERE known_to IS NULL" in sql:
        return [(3, Decimal("-8484000000.000000"))]
    if "agg_company_annual" in sql and "LIMIT 10" in sql:
        return [("0000040545", "GENERAL ELECTRIC CO", Decimal("120000000000"))]
    if "agg_company_annual" in sql:
        return [(2, Decimal("120000000000"), Decimal("-8484000000"), Decimal("370000000000"))]
    if "dim_company" in sql:
        return [(ROW_COUNTS[verify.COMPANIES],)]
    if "dim_institution" in sql:
        return [(6,)]
    if "2018-03-31" in sql:
        return [
            (
                "NetIncomeLoss",
                "USD",
                date(2017, 1, 1),
                date(2017, 12, 31),
                Decimal("-5786000000.000000"),
                1,
                date(2018, 2, 23),
            )
        ]
    if "2019-03-31" in sql and "SELECT metric," in sql:
        return [
            (
                "net_income",
                "NetIncomeLoss",
                date(2017, 1, 1),
                date(2017, 12, 31),
                Decimal("-8484000000"),
                2,
                date(2019, 2, 26),
            )
        ]
    if "2019-03-31" in sql:
        return [
            (
                "NetIncomeLoss",
                "USD",
                date(2017, 1, 1),
                date(2017, 12, 31),
                Decimal("-8484000000.000000"),
                2,
                date(2019, 2, 26),
            )
        ]
    if "first_accn =" in sql:
        return [("0000040545", "NetIncomeLoss", date(2017, 12, 31), Decimal("-5786000000"))]
    if "metric = 'net_income'" in sql:
        return [
            (
                "NetIncomeLoss",
                date(2017, 1, 1),
                date(2017, 12, 31),
                Decimal("-8484000000"),
                2,
                date(2019, 2, 26),
            )
        ]
    if "fct_financial_fact" in sql:
        return [(4, Decimal("-14270000000.000000"))]
    raise AssertionError(f"unhandled Trino SQL in fake: {sql}")


class _FakeServingStore:
    def __init__(self, *, locked: bool = False) -> None:
        self.migrated = False
        self.locked = locked
        self.publications: dict[str, PublicationRecord] = {
            name: PublicationRecord("r1", "sec", name, snap, ROW_COUNTS[name], "publish", NOW)
            for name, snap in SNAPSHOTS.items()
        }
        self.builds: dict[str, dict[str, Any]] = {}

    def migrate(self) -> None:
        self.migrated = True

    def current_publications(self) -> dict[str, PublicationRecord]:
        return dict(self.publications)

    @contextmanager
    def rebuild_lock(self) -> Iterator[None]:
        if self.locked:
            raise RuntimeError("another serving rebuild is running")
        self.locked = True
        try:
            yield
        finally:
            self.locked = False

    def start_build(self, build_id: str, colour: str, started_at: datetime) -> None:
        self.builds[build_id] = {
            "colour": schema.check_colour(colour),
            "started_at": started_at,
            "status": "running",
            "details": {},
        }

    def finish_build(
        self, build_id: str, status: str, finished_at: datetime, details: dict[str, Any]
    ) -> None:
        self.builds[build_id].update(status=status, finished_at=finished_at, details=details)

    def latest_success(self, colour: str) -> dict[str, Any] | None:
        done = [
            b
            for b in self.builds.values()
            if b["colour"] == colour and b["status"] == "success"
        ]
        return done[-1]["details"] if done else None


def test_serving_store_sql_and_advisory_lock_against_fake_postgres() -> None:
    executed: list[tuple[str, Any]] = []
    lock_granted = True

    class _Cur:
        def __init__(self) -> None:
            self._rows: list[Any] = []

        def execute(self, sql: str, params: Any = None) -> None:
            executed.append((sql.strip(), params))
            if "pg_try_advisory_lock" in sql:
                self._rows = [(lock_granted,)]
            elif "FROM ops.serving_builds" in sql:
                self._rows = [(json.dumps({"snapshots": SNAPSHOTS}),)]
            else:
                self._rows = []

        def fetchone(self) -> Any:
            return self._rows[0] if self._rows else None

        def __enter__(self) -> _Cur:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    class _Conn:
        autocommit = False

        def cursor(self) -> _Cur:
            return _Cur()

        def __enter__(self) -> _Conn:
            return self

        def __exit__(self, *_: Any) -> None:
            return None

    store = ServingStore("postgresql://localhost/test", connect_fn=lambda _dsn: _Conn())
    store.migrate()
    with store.rebuild_lock():
        store.start_build("b1", "serving_a", NOW)
        store.finish_build("b1", "success", NOW, {"snapshots": SNAPSHOTS})

    assert any("pg_advisory_unlock" in sql for sql, _ in executed)
    assert store.latest_success("serving_a") == {"snapshots": SNAPSHOTS}

    with pytest.raises(ValueError, match="invalid build status"):
        store.finish_build("b1", "unknown", NOW, {})

    lock_granted = False
    with pytest.raises(RuntimeError, match="another serving rebuild is running"):
        with store.rebuild_lock():
            pass


def test_rebuild_blue_green_switch_and_credential_safety() -> None:
    ch = _FakeClickHouse()
    store = _FakeServingStore()
    logs: list[str] = []

    first = build.rebuild(ch, store, _fake_trino, LAKE, log=logs.append)  # type: ignore[arg-type]
    assert first.ok is True
    assert first.colour == "serving_a"
    assert build.live_colour(ch) == "serving_a"  # type: ignore[arg-type]
    assert verify.check_serving_views(ch, "serving_a").ok  # type: ignore[arg-type]

    # Credential DDL must always carry secret=True, and `lake` must be dropped afterwards.
    lake_creates = [(s, cfg, sec) for s, cfg, sec in ch.executed if "DataLakeCatalog" in s]
    assert len(lake_creates) == 1
    assert lake_creates[0][1] == {"allow_database_iceberg": 1}
    assert lake_creates[0][2] is True
    dict_creates = [sec for s, _, sec in ch.executed if s.startswith("CREATE DICTIONARY")]
    assert dict_creates == [True, True]
    metric_year_slices = [s for s, _, _ in ch.executed if "INSERT INTO serving_a.sec_metric_year" in s]
    assert len(metric_year_slices) == build.METRIC_YEAR_SLICES

    saved = store.builds[first.build_id]
    assert saved["status"] == "success"
    assert saved["details"]["tables"]["trades"]["rows"] == ROW_COUNTS[verify.TRADES]

    # Next rebuild automatically targets serving_b while serving_a was live.
    second = build.rebuild(ch, store, _fake_trino, LAKE, log=logs.append)  # type: ignore[arg-type]
    assert second.ok is True
    assert second.colour == "serving_b"
    assert build.live_colour(ch) == "serving_b"  # type: ignore[arg-type]


def test_failed_rebuild_leaves_live_colour_untouched_and_rolls_back_partial_switch() -> None:
    ch = _FakeClickHouse()
    store = _FakeServingStore()

    initial = build.rebuild(ch, store, _fake_trino, LAKE, log=lambda _m: None)  # type: ignore[arg-type]
    assert initial.ok and initial.colour == "serving_a"

    # Case 1: verification mismatch aborts before switching views.
    ch.verify_mismatch = True
    bad_verify = build.rebuild(ch, store, _fake_trino, LAKE, log=lambda _m: None)  # type: ignore[arg-type]
    assert not bad_verify.ok
    assert bad_verify.colour == "serving_b"
    assert build.live_colour(ch) == "serving_a"  # type: ignore[arg-type]
    assert verify.check_serving_views(ch, "serving_a").ok  # type: ignore[arg-type]
    assert store.builds[bad_verify.build_id]["status"] == "failed"
    ch.verify_mismatch = False

    # Case 2: mid-switch ClickHouseError puts already-moved views back on serving_a.
    ch.fail_on_view_number = 4
    mid_switch = build.rebuild(ch, store, _fake_trino, LAKE, log=lambda _m: None)  # type: ignore[arg-type]
    assert not mid_switch.ok
    assert verify.check_serving_views(ch, "serving_a").ok  # type: ignore[arg-type]

    # Case 3: published row-count mismatch fails during load and leaves serving_a live.
    ch.table_counts["trades"] = 999
    bad_count = build.rebuild(ch, store, _fake_trino, LAKE, log=lambda _m: None)  # type: ignore[arg-type]
    assert not bad_count.ok
    assert "publication says" in (bad_count.error or "")
    assert build.live_colour(ch) == "serving_a"  # type: ignore[arg-type]


def test_verify_handles_missing_snapshots_query_errors_and_split_views() -> None:
    with pytest.raises(ValueError, match="no snapshot id"):
        verify.build_checks("serving_a", {verify.TRADES: 1})

    ch = _FakeClickHouse()
    results = verify.verify_colour(
        ch,  # type: ignore[arg-type]
        lambda _sql: (_ for _ in ()).throw(RuntimeError("trino down")),
        "serving_a",
        SNAPSHOTS,
    )
    assert len(results) == 10
    assert all(not r.ok and "trino down" in r.detail for r in results)

    # Split views across two colours are caught by check_serving_views.
    build.switch_views(ch, "serving_a")  # type: ignore[arg-type]
    ch.views["company_annual"] = "SELECT * FROM serving_b.company_annual"
    split = verify.check_serving_views(ch, "serving_a")  # type: ignore[arg-type]
    assert not split.ok
    assert "company_annual->serving_b" in split.detail


def test_timed_bench_and_cli_commands(tmp_path: Path) -> None:
    ticks = iter([0.0, 0.010, 0.100, 0.130, 0.200, 0.220])
    calls = 0

    def work() -> str:
        nonlocal calls
        calls += 1
        return "done"

    stats = bench.timed(work, runs=3, clock=lambda: next(ticks))
    assert calls == bench.WARMUPS + 3
    assert stats == {"p50_ms": 20.0, "p95_ms": 30.0, "result": "done"}
    with pytest.raises(ValueError, match="runs must be >= 1"):
        bench.timed(work, runs=0)

    ch = _FakeClickHouse()
    store = _FakeServingStore()

    assert main(["bench", "--runs", "0"], client=ch, store=store, trino=_fake_trino) == 2  # type: ignore[arg-type]
    assert main(["verify"], client=ch, store=store, trino=_fake_trino) == 1  # type: ignore[arg-type]

    assert main(["rebuild"], client=ch, store=store, trino=_fake_trino, lake=LAKE) == 0  # type: ignore[arg-type]
    assert main(["verify"], client=ch, store=store, trino=_fake_trino) == 0  # type: ignore[arg-type]

    out_path = tmp_path / "bench.json"
    rc = main(
        ["bench", "--runs", "2", "--out", str(out_path)],
        client=ch,  # type: ignore[arg-type]
        store=store,  # type: ignore[arg-type]
        trino=_fake_trino,
    )
    assert rc == 0
    report = json.loads(out_path.read_text(encoding="utf-8"))
    assert report["colour"] == "serving_a"
    assert len(report["queries"]) == 9
    assert len(report["index_pairs"]) == 5
    assert all(q["same_rows"] for q in report["queries"])

    # Empty serving views fail read_parameters cleanly via minOrNull/maxOrNull.
    ch.bench_empty = True
    assert (
        main(
            ["bench", "--runs", "1", "--out", str(out_path)],
            client=ch,  # type: ignore[arg-type]
            store=store,  # type: ignore[arg-type]
            trino=_fake_trino,
        )
        == 1
    )
    ch.bench_empty = False

    # Answer divergence between Trino and ClickHouse returns exit code 1.
    ch.bench_mismatch = True
    assert (
        main(
            ["bench", "--runs", "1", "--out", str(out_path)],
            client=ch,  # type: ignore[arg-type]
            store=store,  # type: ignore[arg-type]
            trino=_fake_trino,
        )
        == 1
    )
