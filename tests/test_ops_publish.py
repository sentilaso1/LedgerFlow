from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

import pytest

from ledgerflow.ops.domains import GoldTable, get_domain
from ledgerflow.ops.publish import evaluate_publish_gate, publish_domain
from ledgerflow.ops.store import (
    DqRecord,
    PublicationRecord,
    ReconciliationRecord,
)
from ledgerflow.ops.warehouse import TrinoSettings, TrinoWarehouse

NOW = datetime(2026, 12, 29, 14, 0, 0, tzinfo=timezone.utc)


class _FakePublishStore:
    def __init__(
        self,
        dq: list[DqRecord] | None = None,
        recon: list[ReconciliationRecord] | None = None,
    ) -> None:
        self.dq = list(dq or [])
        self.recon = list(recon or [])
        self.publications_by_key: dict[tuple[str, str, str], PublicationRecord] = {}
        self.tx_batches: list[int] = []
        self.finished: dict[str, str] = {}
        self.current: dict[str, PublicationRecord] = {}

    def latest_finished_status(self, domain: str) -> str | None:
        return self.finished.get(domain)

    def get_current_publications(self) -> dict[str, PublicationRecord]:
        return dict(self.current)

    def get_dq_results(self, run_id: str) -> list[DqRecord]:
        return [r for r in self.dq if r.run_id == run_id]

    def get_reconciliation_results(self, run_id: str) -> list[ReconciliationRecord]:
        return [r for r in self.recon if r.run_id == run_id]

    def record_publications(self, records: Sequence[PublicationRecord]) -> None:
        self.tx_batches.append(len(records))
        for rec in records:
            self.publications_by_key[(rec.run_id, rec.table_name, rec.reason)] = rec

    def get_run_publications(self, run_id: str) -> list[PublicationRecord]:
        return [
            v
            for (rid, _, _), v in sorted(self.publications_by_key.items())
            if rid == run_id
        ]


class _FakePublishWarehouse:
    def __init__(
        self,
        snapshots: dict[tuple[str, str], int | None],
        counts: dict[tuple[str, str, int], int],
        *,
        view_count_override: dict[str, int] | None = None,
    ) -> None:
        self.snapshots = dict(snapshots)
        self.counts = dict(counts)
        self.view_count_override = dict(view_count_override or {})
        self.views: dict[str, tuple[GoldTable, int]] = {}
        self.ops: list[tuple[Any, ...]] = []

    def current_snapshot_id(self, schema: str, table: str) -> int | None:
        self.ops.append(("current_snapshot_id", schema, table))
        return self.snapshots.get((schema, table))

    def snapshot_row_count(self, schema: str, table: str, snapshot_id: int) -> int:
        self.ops.append(("snapshot_row_count", schema, table, snapshot_id))
        return self.counts[(schema, table, snapshot_id)]

    def ensure_published_schema(self) -> None:
        self.ops.append(("ensure_published_schema",))

    def create_published_view(self, gold: GoldTable, snapshot_id: int) -> None:
        self.ops.append(("create_published_view", gold.qualified_name, snapshot_id))
        self.views[gold.name] = (gold, snapshot_id)

    def published_view_row_count(self, gold: GoldTable) -> int:
        self.ops.append(("published_view_row_count", gold.qualified_name))
        if gold.name in self.view_count_override:
            return self.view_count_override[gold.name]
        stored_gold, snap_id = self.views[gold.name]
        return self.counts[(stored_gold.schema, stored_gold.name, snap_id)]


def _ok_dq(run_id: str, *, include_warn: bool = False) -> list[DqRecord]:
    rows = [
        DqRecord(run_id, "model.ledgerflow.fct_crypto_trade", "model", "success", None, 1.2, "OK"),
        DqRecord(run_id, "test.ledgerflow.not_null_trade_id", "test", "pass", 0, 0.1, None),
    ]
    if include_warn:
        rows.append(
            DqRecord(run_id, "test.ledgerflow.warn_check", "test", "warn", 2, 0.1, "2 warnings")
        )
    return rows


def _ok_recon(run_id: str) -> list[ReconciliationRecord]:
    return [
        ReconciliationRecord(
            run_id, "coinbase_trades:BTC-USD", 100, 100, 100, 100, 0, 0, "ok", None, NOW
        ),
        ReconciliationRecord(
            run_id, "coinbase_trades_quarantine", 0, 0, 0, 0, 0, 0, "ok", None, NOW
        ),
    ]


def _crypto_warehouse(
    *,
    missing_last_snapshot: bool = False,
    view_override: dict[str, int] | None = None,
) -> _FakePublishWarehouse:
    golds = get_domain("crypto").gold_tables
    snaps: dict[tuple[str, str], int | None] = {}
    counts: dict[tuple[str, str, int], int] = {}
    for idx, gold in enumerate(golds, start=1):
        snap_id = 1000 + idx
        snaps[(gold.schema, gold.name)] = snap_id
        counts[(gold.schema, gold.name, snap_id)] = 500 * idx
    if missing_last_snapshot:
        last = golds[-1]
        snaps[(last.schema, last.name)] = None
    return _FakePublishWarehouse(snaps, counts, view_count_override=view_override)


@pytest.mark.parametrize(
    ("dq_rows", "recon_rows", "expected_fragment"),
    [
        ([], _ok_recon("r1"), "no dq_results"),
        (
            _ok_dq("r1")
            + [DqRecord("r1", "test.ledgerflow.bad", "test", "fail", 4, 0.2, "4 failures")],
            _ok_recon("r1"),
            "test.ledgerflow.bad:fail",
        ),
        (
            _ok_dq("r1")
            + [DqRecord("r1", "model.ledgerflow.broken", "model", "error", None, 0.5, "SQL error")],
            _ok_recon("r1"),
            "model.ledgerflow.broken:error",
        ),
        (
            _ok_dq("r1")
            + [DqRecord("r1", "model.ledgerflow.downstream", "model", "skipped", None, 0.0, None)],
            _ok_recon("r1"),
            "model.ledgerflow.downstream:skipped",
        ),
        (_ok_dq("r1"), [], "no reconciliation_results"),
        (
            _ok_dq("r1"),
            [
                ReconciliationRecord(
                    "r1", "coinbase_trades:BTC-USD", 100, 100, 100, 99, 0, -1, "failed", "diff", NOW
                )
            ],
            "coinbase_trades:BTC-USD",
        ),
    ],
)
def test_gate_refuses_on_each_bad_condition_and_touches_nothing(
    dq_rows: list[DqRecord],
    recon_rows: list[ReconciliationRecord],
    expected_fragment: str,
):
    decision = evaluate_publish_gate(dq_rows, recon_rows)
    assert decision.allowed is False
    assert expected_fragment in decision.reason

    store = _FakePublishStore(dq=dq_rows, recon=recon_rows)
    wh = _crypto_warehouse()
    outcome = publish_domain("r1", "crypto", store, wh, now=NOW)  # type: ignore[arg-type]

    assert outcome.allowed is False
    assert expected_fragment in outcome.reason
    assert outcome.publications == []
    assert wh.ops == []
    assert wh.views == {}
    assert store.publications_by_key == {}


def test_publish_resolves_all_snapshots_before_first_view_and_retry_is_idempotent():
    store = _FakePublishStore(dq=_ok_dq("r-ok", include_warn=True), recon=_ok_recon("r-ok"))
    wh = _crypto_warehouse()

    outcome = publish_domain("r-ok", "crypto", store, wh, now=NOW)  # type: ignore[arg-type]
    assert outcome.allowed is True
    assert len(outcome.publications) == 3
    assert store.tx_batches == [3]

    # Verify all 3 snapshot ids and snapshot row counts were resolved before ensure_published_schema
    # and before the very first create_published_view call.
    first_schema_idx = wh.ops.index(("ensure_published_schema",))
    first_view_idx = next(i for i, op in enumerate(wh.ops) if op[0] == "create_published_view")
    resolve_indices = [
        i
        for i, op in enumerate(wh.ops)
        if op[0] in ("current_snapshot_id", "snapshot_row_count")
    ]
    assert len(resolve_indices) == 6
    assert max(resolve_indices) < first_schema_idx < first_view_idx

    # Retry on same run_id is idempotent: no duplicate publication rows.
    outcome_retry = publish_domain("r-ok", "crypto", store, wh, now=NOW)  # type: ignore[arg-type]
    assert outcome_retry.allowed is True
    assert len(store.get_run_publications("r-ok")) == 3


def test_publish_aborts_before_creating_any_view_when_a_later_snapshot_is_missing():
    store = _FakePublishStore(dq=_ok_dq("r-miss"), recon=_ok_recon("r-miss"))
    wh = _crypto_warehouse(missing_last_snapshot=True)

    with pytest.raises(RuntimeError, match="no current 'main' snapshot"):
        publish_domain("r-miss", "crypto", store, wh, now=NOW)  # type: ignore[arg-type]

    assert wh.views == {}
    assert not any(op[0] == "create_published_view" for op in wh.ops)
    assert store.publications_by_key == {}


def test_publish_aborts_without_recording_publications_if_view_count_mismatches():
    store = _FakePublishStore(dq=_ok_dq("r-mismatch"), recon=_ok_recon("r-mismatch"))
    wh = _crypto_warehouse(view_override={"crypto_bars_1m": 999_999})

    with pytest.raises(RuntimeError, match="count"):
        publish_domain("r-mismatch", "crypto", store, wh, now=NOW)  # type: ignore[arg-type]

    assert store.publications_by_key == {}


def test_trino_warehouse_sql_order_during_publish():
    executed_sql: list[str] = []

    class _Cursor:
        description = [("col",)]

        def __init__(self) -> None:
            self._rows: list[tuple[Any, ...]] = []

        def execute(self, sql: str) -> None:
            executed_sql.append(sql)
            if "$snapshots" in sql and "$refs" in sql:
                self._rows = [(777,)]
            elif sql.startswith("SELECT count(*)"):
                self._rows = [(42,)]
            else:
                self._rows = []

        def fetchall(self) -> list[tuple[Any, ...]]:
            return self._rows

    class _Conn:
        def cursor(self) -> _Cursor:
            return _Cursor()

    wh = TrinoWarehouse(TrinoSettings(), connect_fn=lambda _cfg: _Conn())
    store = _FakePublishStore(dq=_ok_dq("r-sql"), recon=_ok_recon("r-sql"))

    outcome = publish_domain("r-sql", "crypto", store, wh, now=NOW)  # type: ignore[arg-type]
    assert outcome.allowed is True

    first_create_view = next(
        i for i, s in enumerate(executed_sql) if s.startswith("CREATE OR REPLACE VIEW")
    )
    snapshot_lookups = [i for i, s in enumerate(executed_sql) if "$snapshots" in s]
    assert len(snapshot_lookups) == 3
    assert max(snapshot_lookups) < first_create_view


def test_failed_view_check_puts_moved_views_back_on_the_last_good_snapshot():
    store = _FakePublishStore(_ok_dq("r1"), _ok_recon("r1"))
    golds = get_domain("crypto").gold_tables
    for gold in golds:
        store.current[gold.qualified_name] = PublicationRecord(
            "r0", "crypto", gold.qualified_name, 7, 1, "publish", NOW
        )
    warehouse = _crypto_warehouse(view_override={golds[1].name: -1})
    with pytest.raises(RuntimeError, match="count"):
        publish_domain("r1", "crypto", store, warehouse, now=NOW)
    assert {name: snap for name, (_, snap) in warehouse.views.items()} == {golds[0].name: 7, golds[1].name: 7}
    assert store.tx_batches == []


@pytest.mark.parametrize(("macro_status", "held"), [("failed", True), ("success", False), (None, False)])
def test_shared_table_is_held_while_the_other_domain_is_broken(macro_status: str | None, held: bool):
    store = _FakePublishStore(_ok_dq("r1"), _ok_recon("r1"))
    if macro_status:
        store.finished["macro"] = macro_status
    golds = get_domain("fdic").gold_tables
    warehouse = _FakePublishWarehouse(
        {(g.schema, g.name): 5 for g in golds}, {(g.schema, g.name, 5): 10 for g in golds}
    )
    outcome = publish_domain("r1", "fdic", store, warehouse, now=NOW)
    assert outcome.allowed
    assert ("ds.bank_failure_features_macro" in outcome.held) is held
    assert ("bank_failure_features_macro" in warehouse.views) is not held
    assert "bank_failure_features" in warehouse.views
