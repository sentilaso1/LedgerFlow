from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

import pytest

from ledgerflow.ops.domains import GoldTable
from ledgerflow.ops.maintenance import run_maintenance, should_maintain_gold_table
from ledgerflow.ops.store import PublicationRecord

NOW = datetime(2026, 12, 29, 16, 0, 0, tzinfo=timezone.utc)


class _FakeMaintStore:
    def __init__(self, current: dict[str, PublicationRecord] | None = None) -> None:
        self.current: dict[str, PublicationRecord] = dict(current or {})
        self.recorded: list[PublicationRecord] = []

    def get_current_publications(self) -> dict[str, PublicationRecord]:
        return dict(self.current)

    def record_publications(self, records: Sequence[PublicationRecord]) -> None:
        for rec in records:
            self.recorded.append(rec)
            self.current[rec.table_name] = rec


class _FakeMaintWarehouse:
    def __init__(
        self,
        *,
        current_snaps: dict[tuple[str, str], int | None] | None = None,
        after_optimize_snaps: dict[tuple[str, str], int] | None = None,
        snap_counts: dict[tuple[str, str, int], int] | None = None,
        stream_exists: bool = True,
    ) -> None:
        self.current_snaps = dict(current_snaps or {})
        self.after_optimize_snaps = dict(after_optimize_snaps or {})
        self.snap_counts = dict(snap_counts or {})
        self.stream_exists = stream_exists
        self.views: dict[str, int] = {}
        self.ops: list[tuple[Any, ...]] = []

    def current_snapshot_id(self, schema: str, table: str) -> int | None:
        return self.current_snaps.get((schema, table))

    def snapshot_row_count(self, schema: str, table: str, snapshot_id: int) -> int:
        return self.snap_counts[(schema, table, snapshot_id)]

    def ensure_published_schema(self) -> None:
        self.ops.append(("ensure_published_schema",))

    def create_published_view(self, gold: GoldTable, snapshot_id: int) -> None:
        self.ops.append(("create_published_view", gold.qualified_name, snapshot_id))
        self.views[gold.qualified_name] = snapshot_id

    def published_view_row_count(self, gold: GoldTable) -> int:
        snap = self.views[gold.qualified_name]
        return self.snap_counts[(gold.schema, gold.name, snap)]

    def table_exists(self, schema: str, table: str) -> bool:
        if (schema, table) == ("stream", "coinbase_trades"):
            return self.stream_exists
        return True

    def optimize_table(self, schema: str, table: str) -> None:
        self.ops.append(("optimize_table", schema, table))
        if (schema, table) in self.after_optimize_snaps:
            self.current_snaps[(schema, table)] = self.after_optimize_snaps[(schema, table)]

    def expire_snapshots(self, schema: str, table: str, retention_days: int) -> None:
        self.ops.append(("expire_snapshots", schema, table, retention_days))


def test_maintenance_skips_when_published_snapshot_is_not_current():
    pub = PublicationRecord(
        run_id="r1",
        domain="fdic",
        table_name="marts.fct_bank_quarter",
        snapshot_id=100,
        row_count=5000,
        reason="publish",
        published_at=NOW,
    )
    allowed, reason = should_maintain_gold_table(pub, 101)
    assert allowed is False
    assert "expiring could delete a snapshot that users read" in reason

    store = _FakeMaintStore({"marts.fct_bank_quarter": pub})
    wh = _FakeMaintWarehouse(
        current_snaps={("marts", "fct_bank_quarter"): 101},
        stream_exists=False,
    )

    actions = run_maintenance(store, wh, retention_days=7, now=NOW)  # type: ignore[arg-type]
    by_table = {a.table_name: a for a in actions}

    bank_act = by_table["marts.fct_bank_quarter"]
    assert bank_act.action == "skipped"
    assert bank_act.repinned is False
    assert bank_act.expired is False
    assert "100 != current snapshot 101" in bank_act.reason
    assert wh.ops == []
    assert store.recorded == []
    assert by_table["stream.coinbase_trades"].action == "skipped"


def test_maintenance_compacts_repins_with_compaction_reason_and_expires():
    pub_compact = PublicationRecord(
        run_id="r1",
        domain="crypto",
        table_name="marts.fct_crypto_trade",
        snapshot_id=200,
        row_count=38_000,
        reason="publish",
        published_at=NOW,
    )
    pub_noop = PublicationRecord(
        run_id="r1",
        domain="crypto",
        table_name="ds.crypto_bars_1m",
        snapshot_id=300,
        row_count=78,
        reason="publish",
        published_at=NOW,
    )
    store = _FakeMaintStore(
        {
            "marts.fct_crypto_trade": pub_compact,
            "ds.crypto_bars_1m": pub_noop,
        }
    )
    wh = _FakeMaintWarehouse(
        current_snaps={
            ("marts", "fct_crypto_trade"): 200,
            ("ds", "crypto_bars_1m"): 300,
        },
        after_optimize_snaps={
            ("marts", "fct_crypto_trade"): 201,  # optimize created compacted snapshot 201
        },
        snap_counts={
            ("marts", "fct_crypto_trade", 200): 38_000,
            ("marts", "fct_crypto_trade", 201): 38_000,
            ("ds", "crypto_bars_1m", 300): 78,
        },
        stream_exists=True,
    )

    actions = run_maintenance(store, wh, retention_days=14, now=NOW)  # type: ignore[arg-type]
    by_table = {a.table_name: a for a in actions}

    trade_act = by_table["marts.fct_crypto_trade"]
    assert trade_act.action == "maintained"
    assert trade_act.repinned is True
    assert trade_act.expired is True
    assert trade_act.current_snapshot_id == 201

    bars_act = by_table["ds.crypto_bars_1m"]
    assert bars_act.action == "maintained"
    assert bars_act.repinned is False
    assert bars_act.expired is True

    stream_act = by_table["stream.coinbase_trades"]
    assert stream_act.action == "optimized"
    assert ("optimize_table", "stream", "coinbase_trades") in wh.ops
    assert not any(
        op[0] == "expire_snapshots" and op[1] == "stream" for op in wh.ops
    )

    assert len(store.recorded) == 1
    comp_pub = store.recorded[0]
    assert comp_pub.table_name == "marts.fct_crypto_trade"
    assert comp_pub.snapshot_id == 201
    assert comp_pub.row_count == 38_000
    assert comp_pub.reason == "compaction"
    assert ("expire_snapshots", "marts", "fct_crypto_trade", 14) in wh.ops


def test_maintenance_refuses_to_repin_or_expire_if_row_count_changed():
    pub = PublicationRecord(
        run_id="r1",
        domain="crypto",
        table_name="marts.fct_crypto_trade",
        snapshot_id=200,
        row_count=1000,
        reason="publish",
        published_at=NOW,
    )
    store = _FakeMaintStore({"marts.fct_crypto_trade": pub})
    wh = _FakeMaintWarehouse(
        current_snaps={("marts", "fct_crypto_trade"): 200},
        after_optimize_snaps={("marts", "fct_crypto_trade"): 201},
        snap_counts={("marts", "fct_crypto_trade", 201): 1005},
    )

    with pytest.raises(RuntimeError, match="row count changed"):
        run_maintenance(store, wh, retention_days=7, now=NOW)  # type: ignore[arg-type]

    assert store.recorded == []
    assert not any(op[0] == "create_published_view" for op in wh.ops)
    assert not any(op[0] == "expire_snapshots" for op in wh.ops)

    with pytest.raises(ValueError):
        run_maintenance(store, wh, retention_days=0, now=NOW)  # type: ignore[arg-type]
