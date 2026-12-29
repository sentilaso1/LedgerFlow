"""A catalog outage must not look like a missing table."""

import pytest

from ledgerflow.ops.warehouse import TrinoWarehouse


class _CatalogDown(RuntimeError):
    pass


def _warehouse(monkeypatch: pytest.MonkeyPatch, *, rows: list, catalog_up: bool) -> TrinoWarehouse:
    def query_all(self: TrinoWarehouse, sql: str) -> list:
        if sql.startswith("SHOW SCHEMAS"):
            if not catalog_up:
                raise _CatalogDown
            return [("bronze",)]
        return rows

    monkeypatch.setattr(TrinoWarehouse, "_query_all", query_all)
    return TrinoWarehouse(settings=None)  # type: ignore[arg-type]


def test_present_and_missing_tables(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _warehouse(monkeypatch, rows=[(1,)], catalog_up=True).table_exists("bronze", "t") is True
    assert _warehouse(monkeypatch, rows=[], catalog_up=True).table_exists("bronze", "t") is False


def test_outage_raises_instead_of_reporting_a_missing_table(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(_CatalogDown):
        _warehouse(monkeypatch, rows=[], catalog_up=False).table_exists("bronze", "t")
