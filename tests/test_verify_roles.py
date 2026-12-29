"""Tests for scripts/verify_roles.py and for infra/trino/etc/rules.json. No Trino needed."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = ROOT / "infra" / "trino" / "etc" / "rules.json"
PROPERTIES_PATH = ROOT / "infra" / "trino" / "etc" / "access-control.properties"


def _load_module() -> Any:
    spec = importlib.util.spec_from_file_location("verify_roles", ROOT / "scripts" / "verify_roles.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["verify_roles"] = module  # dataclasses needs the module registered
    spec.loader.exec_module(module)
    return module


vr = _load_module()


def load_rules() -> dict[str, Any]:
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


def offline(rules: dict[str, Any]) -> Any:
    return vr.OfflineConnector(vr.RulesModel(rules), vr.SAMPLE_TABLES)


def users() -> dict[str, str]:
    return vr.role_users({})


# ------------------------------------------------------------------------------------- rules.json


def test_rules_file_is_valid_json_with_known_sections() -> None:
    rules = load_rules()
    assert set(rules) <= {"catalogs", "schemas", "tables", "queries", "system_information"}
    assert {"catalogs", "schemas", "tables"} <= set(rules)


def test_rules_use_only_keys_the_model_understands() -> None:
    rules = load_rules()
    allowed_keys = {
        "catalogs": {"user", "catalog", "allow"},
        "schemas": {"user", "catalog", "schema", "owner"},
        "tables": {"user", "catalog", "schema", "table", "privileges"},
        "queries": {"user", "allow"},
        "system_information": {"user", "allow"},
    }
    for section, rule_list in rules.items():
        for rule in rule_list:
            assert set(rule) <= allowed_keys[section], f"{section}: unexpected keys in {rule}"


def test_rules_values_are_valid() -> None:
    rules = load_rules()
    assert all(r["allow"] in {"all", "read-only", "none"} for r in rules["catalogs"])
    valid = {"SELECT", "INSERT", "DELETE", "UPDATE", "OWNERSHIP", "GRANT_SELECT"}
    assert all(set(r["privileges"]) <= valid for r in rules["tables"])
    assert all(isinstance(r["owner"], bool) for r in rules["schemas"])


def test_every_section_ends_with_a_catch_all_that_grants_nothing() -> None:
    rules = load_rules()
    assert rules["catalogs"][-1]["allow"] == "none"
    assert rules["schemas"][-1]["owner"] is False
    assert rules["tables"][-1]["privileges"] == []
    assert rules["queries"][-1]["allow"] == ["execute"]


def test_only_engineer_and_pipeline_user_can_write() -> None:
    rules = load_rules()
    write = {"INSERT", "DELETE", "UPDATE", "OWNERSHIP", "GRANT_SELECT"}
    for rule in rules["tables"]:
        if set(rule["privileges"]) & write:
            assert rule["user"] == "(engineer|ledgerflow)"
    for rule in rules["catalogs"]:
        if rule["allow"] == "all":
            assert rule["user"] == "(engineer|ledgerflow)"
    for rule in rules["schemas"]:
        if rule["owner"]:
            assert rule["user"] == "(engineer|ledgerflow)"


def test_pipeline_user_default_is_covered_by_the_rules() -> None:
    model = vr.RulesModel(load_rules())
    pipeline = users()["pipeline"]
    assert pipeline == "ledgerflow"
    assert model.catalog_access(pipeline, "iceberg") == "all"
    assert "OWNERSHIP" in model.table_privileges(pipeline, "iceberg", "published", "x")
    # the publish step creates a view over a table: the creator needs a grantable SELECT
    assert "GRANT_SELECT" in model.table_privileges(pipeline, "iceberg", "marts", "x")


def test_properties_point_at_the_rules_with_a_refresh_period() -> None:
    props = dict(
        line.split("=", 1)
        for line in PROPERTIES_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.startswith("#")
    )
    assert props["access-control.name"] == "file"
    assert props["security.config-file"].endswith("/rules.json")
    assert props["security.refresh-period"]


def test_rules_json_passes_the_whole_matrix_offline() -> None:
    lines: list[str] = []
    code = vr.verify(offline(load_rules()), users(), strict=True, out=lines.append)
    assert code == 0, "\n".join(lines)
    assert any("PASS" in line for line in lines)


def test_matrix_covers_every_role_and_every_schema() -> None:
    probes = vr.discover(offline(load_rules()), "engineer")
    checks, skipped = vr.build_checks(probes)
    assert skipped == []
    read_schemas = {c.action.schema for c in checks if c.action.kind == "read" and c.action.catalog == "iceberg"}
    assert set(vr.READ_SCHEMAS) <= read_schemas
    for check in checks:
        assert set(check.expect) == set(vr.ROLES)
    kinds = {c.action.kind for c in checks}
    assert {"read", "create_table", "create_view", "create_schema"} <= kinds
    # writes are only ever sent to roles that must be denied
    for check in checks:
        if check.action.kind.startswith("create"):
            assert check.expect["engineer"] is None and check.expect["pipeline"] is None
            assert all(check.expect[r] == "deny" for r in vr.WRITE_DENIED_ROLES)
            assert check.cleanup_sql and check.cleanup_sql.startswith("DROP ")


def test_scratch_name_does_not_clash_with_real_tables() -> None:
    assert vr.SCRATCH.startswith("lf_verify_roles")
    assert all(vr.SCRATCH not in names for names in vr.SAMPLE_TABLES.values())


def test_analyst_is_stopped_if_rules_grant_marts() -> None:
    rules = load_rules()
    rules["tables"].insert(
        1,
        {"user": "analyst", "catalog": "iceberg", "schema": "marts", "table": ".*", "privileges": ["SELECT"]},
    )
    lines: list[str] = []
    code = vr.verify(offline(rules), users(), out=lines.append)
    assert code == 1
    assert any("MISMATCH analyst" in line and "marts" in line for line in lines)


def test_data_scientist_write_privilege_is_a_mismatch() -> None:
    rules = load_rules()
    rules["catalogs"].insert(0, {"user": "data_scientist", "catalog": "iceberg", "allow": "all"})
    rules["tables"].insert(
        0,
        {
            "user": "data_scientist",
            "catalog": "iceberg",
            "schema": "ds",
            "table": ".*",
            "privileges": ["SELECT", "OWNERSHIP"],
        },
    )
    lines: list[str] = []
    code = vr.verify(offline(rules), users(), out=lines.append)
    assert code == 1
    assert any("MISMATCH data_scientist" in line and "create table ds" in line for line in lines)


def test_unknown_user_gets_nothing_but_metadata() -> None:
    model = vr.RulesModel(load_rules())
    other = users()["other"]
    assert not model.decide(other, vr.Action("read", "iceberg", "published", "t"))
    assert model.decide(other, vr.Action("read", "iceberg", "information_schema", "tables"))
    assert model.decide(other, vr.Action("read", "system", "jdbc", "tables"))
    assert not model.decide(other, vr.Action("read", "system", "runtime", "queries"))


def test_a_rule_that_is_too_open_for_everyone_is_caught() -> None:
    rules = load_rules()
    rules["tables"].insert(
        len(rules["tables"]) - 1,
        {"user": ".*", "catalog": "iceberg", "schema": "published", "table": ".*", "privileges": ["SELECT"]},
    )
    code = vr.verify(offline(rules), users(), out=lambda _line: None)
    assert code == 1


# ------------------------------------------------------------------------------------- fakes


class ScriptedConnector:
    """Fake Trino: fixed tables, a deny list, and a record of every statement."""

    def __init__(
        self,
        *,
        deny: set[tuple[str, str]] | None = None,
        errors: set[str] | None = None,
        tables: dict[str, list[str]] | None = None,
        model: Any = None,
    ) -> None:
        self.tables = tables if tables is not None else {k: list(v) for k, v in vr.SAMPLE_TABLES.items()}
        self.model = model
        self.deny = deny or set()
        self.errors = errors or set()
        self.log: list[tuple[str, str]] = []
        self.allow_all_writes = False

    def run(self, user: str, sql: str) -> list[tuple[Any, ...]]:
        self.log.append((user, sql))
        if sql == vr.SCHEMAS_SQL:
            names = sorted(self.tables)
            if self.model is not None:
                names = [s for s in names if self.model.sees_schema(user, "iceberg", s)]
            return [(s,) for s in ["information_schema", *names]]
        if sql == vr.TABLES_SQL:
            return [(s, t) for s in sorted(self.tables) for t in self.tables[s]]
        if sql in self.errors:
            raise RuntimeError("Table does not exist")
        if sql.startswith("DROP "):
            return []
        action = vr.parse_action(sql)
        assert action is not None, sql
        if action.kind.startswith("create") and not self.allow_all_writes and user not in ("engineer", "ledgerflow"):
            raise PermissionError("Access Denied: Cannot create")
        if action.schema == "runtime" and user not in ("engineer", "ledgerflow"):
            raise PermissionError("Access Denied: Cannot select from system.runtime")
        if (user, f"{action.schema}.{action.table}") in self.deny:
            raise PermissionError("Access Denied: Cannot select")
        return [(1,)]


class DeniedWithName(Exception):
    error_name = "PERMISSION_DENIED"


def test_classify_access_denied_variants() -> None:
    assert vr.classify(DeniedWithName("x")) == "deny"
    assert vr.classify(PermissionError("Access Denied: Cannot select from table")) == "deny"
    assert vr.classify(vr.AccessDenied("x")) == "deny"
    assert vr.classify(RuntimeError("Table does not exist")) == "error"


def test_execute_reports_allow_and_deny() -> None:
    conn = ScriptedConnector(deny={("analyst", "marts.fct_bank_quarter")})
    ok = vr.execute(conn, "engineer", 'SELECT * FROM iceberg.marts."fct_bank_quarter" LIMIT 1')
    bad = vr.execute(conn, "analyst", 'SELECT * FROM iceberg.marts."fct_bank_quarter" LIMIT 1')
    assert ok[0] == "allow" and bad[0] == "deny"


def test_matrix_passes_with_a_fake_that_follows_the_rules() -> None:
    model = vr.RulesModel(load_rules())
    deny = {
        (user, f"{schema}.{table}")
        for user in users().values()
        for schema, names in vr.SAMPLE_TABLES.items()
        for table in names
        if not model.decide(user, vr.Action("read", "iceberg", schema, table))
    }
    conn = ScriptedConnector(deny=deny, model=model)
    lines: list[str] = []
    assert vr.verify(conn, users(), out=lines.append) == 0, "\n".join(lines)


def test_a_wrongly_allowed_write_is_reported_and_cleaned_up_by_the_engineer() -> None:
    conn = ScriptedConnector()
    conn.allow_all_writes = True
    lines: list[str] = []
    code = vr.verify(conn, users(), out=lines.append)
    assert code == 1
    drops = [(u, s) for u, s in conn.log if s.startswith("DROP ")]
    assert drops and all(u == "engineer" for u, _ in drops)
    assert any("cleaned up after wrongly allowed write" in line for line in lines)


def test_writes_are_never_sent_to_roles_that_may_write() -> None:
    conn = ScriptedConnector()
    vr.verify(conn, users(), out=lambda _line: None)
    for user, sql in conn.log:
        if sql.startswith("CREATE "):
            assert user not in ("engineer", "ledgerflow")
            assert vr.SCRATCH in sql


def test_unexpected_error_is_a_mismatch_not_a_pass() -> None:
    sql = 'SELECT * FROM iceberg.silver."fdic_financials" LIMIT 1'
    conn = ScriptedConnector(errors={sql})
    lines: list[str] = []
    assert vr.verify(conn, users(), out=lines.append) == 1
    assert any("got error" in line for line in lines)


def test_refuses_to_run_when_the_scratch_name_exists() -> None:
    tables = {k: list(v) for k, v in vr.SAMPLE_TABLES.items()}
    tables["marts"].append(vr.SCRATCH)
    conn = ScriptedConnector(tables=tables)
    lines: list[str] = []
    assert vr.verify(conn, users(), out=lines.append) == 2
    assert not any(sql.startswith("CREATE ") for _, sql in conn.log)


def test_discovery_failure_exits_2() -> None:
    class Broken:
        def run(self, user: str, sql: str) -> list[tuple[Any, ...]]:
            raise ConnectionError("no route to host")

    lines: list[str] = []
    assert vr.verify(Broken(), users(), out=lines.append) == 2
    assert any("cannot run" in line for line in lines)


def test_missing_schema_is_skipped_and_strict_turns_it_into_a_failure() -> None:
    tables = {k: list(v) for k, v in vr.SAMPLE_TABLES.items() if k != "stream"}
    model = vr.RulesModel(load_rules())
    lenient = vr.verify(vr.OfflineConnector(model, tables), users(), out=lambda _line: None)
    strict = vr.verify(vr.OfflineConnector(model, tables), users(), strict=True, out=lambda _line: None)
    assert lenient == 0 and strict == 1


def test_pipeline_user_comes_from_trino_user() -> None:
    assert vr.role_users({"TRINO_USER": "svc_pipeline"})["pipeline"] == "svc_pipeline"
    assert vr.role_users({"TRINO_USER": ""})["pipeline"] == "ledgerflow"


def test_table_output_lists_every_role_and_marks_failures() -> None:
    cells = [
        vr.Cell("read marts.t", "analyst", "deny", "allow", "", False),
        vr.Cell("read marts.t", "engineer", "allow", "allow", "", True),
    ]
    text = vr.render_table(vr.Report(cells=cells))
    for role in vr.ROLES:
        assert role in text
    assert "FAIL:allow (want deny)" in text


def test_parse_action_reads_the_statements_the_script_sends() -> None:
    assert vr.parse_action('SELECT * FROM iceberg.ds."t" LIMIT 1') == vr.Action("read", "iceberg", "ds", "t")
    assert vr.parse_action("CREATE TABLE iceberg.marts.x (id integer)") == vr.Action(
        "create_table", "iceberg", "marts", "x"
    )
    assert vr.parse_action("CREATE SCHEMA iceberg.x") == vr.Action("create_schema", "iceberg", "x", None)
    assert vr.parse_action("SELECT 1") is None


def test_main_offline_mode_passes_on_the_repo_rules(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.delenv("TRINO_USER", raising=False)
    assert vr.main(["--offline", "--strict"]) == 0
    assert "PASS" in capsys.readouterr().out
