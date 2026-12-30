"""Dashboards must come up on a lake that only has the bank data."""

from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

pytest.importorskip("requests")
SOURCE = Path(__file__).resolve().parents[1] / "infra" / "superset" / "provision.py"


@pytest.fixture
def provision(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("SUPERSET_ADMIN_PASSWORD", "test-only")
    monkeypatch.setitem(sys.modules, "yaml", types.ModuleType("yaml"))  # only used to read the dbt docs, faked below
    spec = importlib.util.spec_from_file_location("superset_provision", SOURCE)
    module = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, "superset_provision", module)
    spec.loader.exec_module(module)

    class FakeApi:
        def login(self) -> None: ...

    monkeypatch.setattr(module, "Api", FakeApi)
    monkeypatch.setattr(module, "load_dbt_docs", dict)
    monkeypatch.setattr(module, "provision_database", lambda api: 1)
    monkeypatch.setattr(module, "provision_dashboard", lambda api, ids: (1, {}))
    return module


def fail_for_sec_tables(module, message: str):
    def provision_dataset(api, db_id, table, spec, docs):
        if table in module.COMPANY_DATASETS:
            raise module.ApiError(message)
        return 1

    return provision_dataset


def test_missing_sec_tables_skip_only_the_company_dashboard(provision, monkeypatch, capsys) -> None:
    message = 'POST dataset/ -> 422: {"message":{"table":["Table [x] could not be found, please double check"]}}'
    monkeypatch.setattr(provision, "provision_dataset", fail_for_sec_tables(provision, message))
    assert provision.main() == 0
    assert "skipped" in capsys.readouterr().out


def test_any_other_error_still_stops_provisioning(provision, monkeypatch) -> None:
    monkeypatch.setattr(provision, "provision_dataset", fail_for_sec_tables(provision, "POST dataset/ -> 500: broken"))
    with pytest.raises(provision.ApiError):
        provision.main()
