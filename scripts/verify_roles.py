"""Verify the Trino access roles with real statements.

Connects as each role, runs an allow/deny matrix, prints a table and exits non-zero on any mismatch.

Roles (user names are not proven identities: the local Trino has no password authentication):
  engineer, pipeline (TRINO_USER, default ledgerflow), data_scientist, analyst, other (any unknown name).

What it runs:
  - reads: `SELECT * ... LIMIT 1` on one existing table per schema, found with the engineer account;
  - metadata: information_schema and system.jdbc;
  - writes: only statements that must be denied (CREATE SCHEMA / TABLE / VIEW with the scratch name
    `lf_verify_roles_scratch`). The script refuses to run if that name already exists. If a write is
    wrongly allowed, the script drops the scratch object with the engineer account and reports a mismatch.
    Roles that may write (engineer, pipeline) are not tested with writes.

Modes:
  live     python scripts/verify_roles.py            (needs the stack with access control enabled)
  offline  python scripts/verify_roles.py --offline  (checks rules.json against the matrix; no Trino needed)

Exit code: 0 all as expected, 1 mismatch (or a skipped check with --strict), 2 cannot run.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

CATALOG = "iceberg"
SCRATCH = "lf_verify_roles_scratch"
ENGINEER_USER = "engineer"
DEFAULT_PIPELINE_USER = "ledgerflow"
RULES_PATH = Path(__file__).resolve().parents[1] / "infra" / "trino" / "etc" / "rules.json"

ROLES = ("engineer", "pipeline", "data_scientist", "analyst", "other")
ALL = "*"
READ_SCHEMAS = ("bronze", "staging", "silver", "quarantine", "marts", "ds", "stream", "published")
WRITE_SCHEMAS = ("bronze", "silver", "marts", "ds", "published")
# Schemas each role may read. ALL means every schema.
READ_ACCESS: dict[str, Any] = {
    "engineer": ALL,
    "pipeline": ALL,
    "data_scientist": frozenset({"ds", "published", "marts", "silver"}),
    "analyst": frozenset({"published"}),
    "other": frozenset(),
}
# Roles that must be denied every write. The others are never sent a write.
WRITE_DENIED_ROLES = ("data_scientist", "analyst", "other")

TABLES_SQL = (
    f"SELECT table_schema, table_name FROM {CATALOG}.information_schema.tables "
    "WHERE table_schema <> 'information_schema' ORDER BY 1, 2"
)
SCHEMAS_SQL = f"SELECT schema_name FROM {CATALOG}.information_schema.schemata"


class AccessDenied(Exception):
    """Raised by the offline connector when the rules deny a statement."""


class Connector(Protocol):
    def run(self, user: str, sql: str) -> list[tuple[Any, ...]]: ...


@dataclass(frozen=True)
class Action:
    kind: str  # read | create_table | create_view | create_schema
    catalog: str = CATALOG
    schema: str | None = None
    table: str | None = None


@dataclass
class Check:
    id: str
    sql: str
    action: Action
    expect: Mapping[str, str | None]  # role -> "allow" | "deny" | None (not run)
    cleanup_sql: str | None = None
    rows_check: Callable[[str, list[tuple[Any, ...]]], str | None] | None = None


@dataclass(frozen=True)
class Probes:
    schemas: frozenset[str]
    tables: Mapping[str, str]  # schema -> one existing table or view
    scratch_exists: bool


@dataclass
class Cell:
    check_id: str
    role: str
    expected: str
    actual: str  # allow | deny | error
    detail: str = ""
    ok: bool = True


@dataclass
class Report:
    cells: list[Cell] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def mismatches(self) -> list[Cell]:
        return [c for c in self.cells if not c.ok]


# ---------------------------------------------------------------------------------------------- users


def role_users(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Role label -> Trino user name. The pipeline user comes from TRINO_USER (default ledgerflow)."""
    env = os.environ if env is None else env
    return {
        "engineer": ENGINEER_USER,
        "pipeline": env.get("TRINO_USER") or DEFAULT_PIPELINE_USER,
        "data_scientist": "data_scientist",
        "analyst": "analyst",
        "other": "lf_nobody",
    }


# ---------------------------------------------------------------------------------------------- outcome


def classify(exc: BaseException) -> str:
    """`deny` for an access-control error, `error` for anything else."""
    if isinstance(exc, AccessDenied):
        return "deny"
    if getattr(exc, "error_name", None) == "PERMISSION_DENIED":
        return "deny"
    if "access denied" in str(exc).lower():
        return "deny"
    return "error"


def execute(conn: Connector, user: str, sql: str) -> tuple[str, list[tuple[Any, ...]], str]:
    try:
        rows = conn.run(user, sql)
    except Exception as exc:  # noqa: BLE001 - every failure is classified, never swallowed
        return classify(exc), [], f"{type(exc).__name__}: {str(exc)[:160]}"
    return "allow", rows, ""


# ---------------------------------------------------------------------------------------------- discovery


def discover(conn: Connector, user: str = ENGINEER_USER) -> Probes:
    """Find one existing table or view per schema, using the engineer account."""
    schemas = frozenset(str(r[0]) for r in conn.run(user, SCHEMAS_SQL)) - {"information_schema"}
    by_schema: dict[str, list[str]] = {}
    scratch_exists = SCRATCH in schemas
    for schema, table in conn.run(user, TABLES_SQL):
        by_schema.setdefault(str(schema), []).append(str(table))
        if str(table) == SCRATCH:
            scratch_exists = True
    tables: dict[str, str] = {}
    published = sorted(by_schema.get("published", []))
    pair = published[0] if published else None
    for schema, names in by_schema.items():
        names = sorted(names)
        # In marts and ds prefer the table behind the published view, so the definer test uses one pair.
        tables[schema] = pair if pair in names and schema in ("marts", "ds") else names[0]
    return Probes(schemas=schemas | frozenset(tables), tables=tables, scratch_exists=scratch_exists)


# ---------------------------------------------------------------------------------------------- matrix


def _expect(allowed: Callable[[str], bool]) -> dict[str, str | None]:
    return {role: ("allow" if allowed(role) else "deny") for role in ROLES}


def _read_allowed(role: str, schema: str) -> bool:
    access = READ_ACCESS[role]
    return access == ALL or schema in access


def _write_expect() -> dict[str, str | None]:
    return {role: ("deny" if role in WRITE_DENIED_ROLES else None) for role in ROLES}


def _quote(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def build_checks(probes: Probes) -> tuple[list[Check], list[str]]:
    """Return the checks to run and the names of checks skipped because the stack lacks the object."""
    checks: list[Check] = []
    skipped: list[str] = []

    for schema in READ_SCHEMAS:
        table = probes.tables.get(schema)
        if table is None:
            skipped.append(f"read {schema}: no table or view in the schema")
            continue
        checks.append(
            Check(
                id=f"read {schema}.{table}",
                sql=f"SELECT * FROM {CATALOG}.{schema}.{_quote(table)} LIMIT 1",
                action=Action("read", CATALOG, schema, table),
                expect=_expect(lambda role, s=schema: _read_allowed(role, s)),
            )
        )

    checks.append(
        Check(
            id="metadata information_schema.tables",
            sql=f"SELECT count(*) FROM {CATALOG}.information_schema.tables",
            action=Action("read", CATALOG, "information_schema", "tables"),
            expect=_expect(lambda role: True),
        )
    )
    checks.append(
        Check(
            id="metadata system.jdbc.tables",
            sql="SELECT count(*) FROM system.jdbc.tables",
            action=Action("read", "system", "jdbc", "tables"),
            expect=_expect(lambda role: True),
        )
    )
    checks.append(
        Check(
            id="system.runtime.queries is closed",
            sql="SELECT count(*) FROM system.runtime.queries",
            action=Action("read", "system", "runtime", "queries"),
            expect=_expect(lambda role: role in ("engineer", "pipeline")),
        )
    )

    known = probes.schemas

    def visible_schemas(role: str, rows: list[tuple[Any, ...]]) -> str | None:
        seen = {str(r[0]) for r in rows} - {"information_schema"}
        access = READ_ACCESS[role]
        if access == ALL:
            missing = known - seen
            return f"does not list schemas {sorted(missing)}" if missing else None
        extra = seen - access
        return f"lists schemas outside its grant: {sorted(extra)}" if extra else None

    checks.append(
        Check(
            id="visible schemas",
            sql=SCHEMAS_SQL,
            action=Action("read", CATALOG, "information_schema", "schemata"),
            expect=_expect(lambda role: True),
            rows_check=visible_schemas,
        )
    )

    for schema in WRITE_SCHEMAS:
        if schema not in probes.schemas:
            skipped.append(f"create table {schema}: schema does not exist")
            continue
        checks.append(
            Check(
                id=f"write create table {schema}.{SCRATCH}",
                sql=f"CREATE TABLE {CATALOG}.{schema}.{SCRATCH} (id integer)",
                action=Action("create_table", CATALOG, schema, SCRATCH),
                expect=_write_expect(),
                cleanup_sql=f"DROP TABLE IF EXISTS {CATALOG}.{schema}.{SCRATCH}",
            )
        )
    if "published" not in probes.schemas:
        skipped.append("create view published: schema does not exist")
    else:
        checks.append(
            Check(
                id=f"write create view published.{SCRATCH}",
                sql=f"CREATE VIEW {CATALOG}.published.{SCRATCH} AS SELECT 1 AS id",
                action=Action("create_view", CATALOG, "published", SCRATCH),
                expect=_write_expect(),
                cleanup_sql=f"DROP VIEW IF EXISTS {CATALOG}.published.{SCRATCH}",
            )
        )
    checks.append(
        Check(
            id=f"write create schema {SCRATCH}",
            sql=f"CREATE SCHEMA {CATALOG}.{SCRATCH}",
            action=Action("create_schema", CATALOG, SCRATCH, None),
            expect=_write_expect(),
            cleanup_sql=f"DROP SCHEMA IF EXISTS {CATALOG}.{SCRATCH}",
        )
    )
    return checks, skipped


def run_matrix(
    conn: Connector,
    users: Mapping[str, str],
    checks: Sequence[Check],
    *,
    cleanup_user: str = ENGINEER_USER,
) -> Report:
    report = Report()
    for check in checks:
        for role in ROLES:
            expected = check.expect.get(role)
            if expected is None:
                continue
            actual, rows, detail = execute(conn, users[role], check.sql)
            ok = actual == expected
            if ok and actual == "allow" and check.rows_check is not None:
                problem = check.rows_check(role, rows)
                if problem:
                    ok, detail = False, problem
            report.cells.append(Cell(check.id, role, expected, actual, detail, ok))
            if actual == "allow" and expected == "deny" and check.cleanup_sql:
                _, _, cleanup_detail = execute(conn, cleanup_user, check.cleanup_sql)
                note = f"cleaned up after wrongly allowed write by {role}: {check.cleanup_sql}"
                report.notes.append(note + (f" (cleanup failed: {cleanup_detail})" if cleanup_detail else ""))
    return report


# ---------------------------------------------------------------------------------------------- output


def render_table(report: Report) -> str:
    check_ids = list(dict.fromkeys(c.check_id for c in report.cells))
    cell_map = {(c.check_id, c.role): c for c in report.cells}

    def text(check_id: str, role: str) -> str:
        cell = cell_map.get((check_id, role))
        if cell is None:
            return "-"
        return cell.actual if cell.ok else f"FAIL:{cell.actual} (want {cell.expected})"

    header = ["check", *ROLES]
    rows = [[cid, *(text(cid, role) for role in ROLES)] for cid in check_ids]
    widths = [max(len(r[i]) for r in [header, *rows]) for i in range(len(header))]
    lines = ["  ".join(v.ljust(widths[i]) for i, v in enumerate(r)) for r in [header, *rows]]
    lines.insert(1, "  ".join("-" * w for w in widths))
    return "\n".join(lines)


def summarize(report: Report) -> str:
    run = len(report.cells)
    bad = report.mismatches
    lines = [f"{run} statements run, {len(bad)} mismatches, {len(report.skipped)} checks skipped"]
    for cell in bad:
        extra = f" - {cell.detail}" if cell.detail else ""
        lines.append(f"  MISMATCH {cell.role}: {cell.check_id}: wanted {cell.expected}, got {cell.actual}{extra}")
    lines.extend(f"  note: {n}" for n in report.notes)
    lines.extend(f"  skipped: {s}" for s in report.skipped)
    return "\n".join(lines)


def verify(
    conn: Connector,
    users: Mapping[str, str],
    *,
    strict: bool = False,
    out: Callable[[str], None] = print,
) -> int:
    try:
        probes = discover(conn, users["engineer"])
    except Exception as exc:  # noqa: BLE001
        out(f"cannot run: discovery as {users['engineer']} failed: {type(exc).__name__}: {str(exc)[:200]}")
        return 2
    if probes.scratch_exists:
        out(f"cannot run: the scratch name {SCRATCH!r} already exists. Drop it by hand, then run again.")
        return 2
    checks, skipped = build_checks(probes)
    report = run_matrix(conn, users, checks)
    report.skipped = skipped
    out("== Trino access roles ==")
    out("users: " + ", ".join(f"{role}={users[role]}" for role in ROLES))
    out(render_table(report))
    out(summarize(report))
    if report.mismatches:
        out("FAIL")
        return 1
    if strict and skipped:
        out("FAIL (--strict: some checks were skipped)")
        return 1
    out("PASS")
    return 0


# ---------------------------------------------------------------------------------------------- offline


class RulesModel:
    """Evaluate rules.json the way Trino's file-based access control does: first matching rule wins.

    This is our reading of the rule file, not Trino itself. It ignores `group`, `role` and column rules,
    which rules.json does not use (a test enforces that).
    """

    def __init__(self, rules: Mapping[str, Any]) -> None:
        self.rules = rules

    @classmethod
    def load(cls, path: Path = RULES_PATH) -> RulesModel:
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def _first(self, section: str, **attrs: str) -> Mapping[str, Any] | None:
        for rule in self.rules.get(section, []):
            if all(re.fullmatch(rule.get(key, ".*"), value) for key, value in attrs.items()):
                return rule
        return None

    def catalog_access(self, user: str, catalog: str) -> str:
        rule = self._first("catalogs", user=user, catalog=catalog)
        return str(rule["allow"]) if rule else "none"

    def table_privileges(self, user: str, catalog: str, schema: str, table: str) -> frozenset[str]:
        rule = self._first("tables", user=user, catalog=catalog, schema=schema, table=table)
        return frozenset(rule.get("privileges", [])) if rule else frozenset()

    def schema_owner(self, user: str, catalog: str, schema: str) -> bool:
        rule = self._first("schemas", user=user, catalog=catalog, schema=schema)
        return bool(rule and rule.get("owner"))

    def decide(self, user: str, action: Action) -> bool:
        access = self.catalog_access(user, action.catalog)
        if access == "none":
            return False
        schema, table = action.schema or "", action.table or ""
        if action.kind == "read":
            if schema == "information_schema":
                return True
            return "SELECT" in self.table_privileges(user, action.catalog, schema, table)
        if action.kind in ("create_table", "create_view"):
            return access == "all" and "OWNERSHIP" in self.table_privileges(user, action.catalog, schema, table)
        if action.kind == "create_schema":
            return access == "all" and self.schema_owner(user, action.catalog, schema)
        raise ValueError(f"unknown action kind {action.kind!r}")

    def sees_schema(self, user: str, catalog: str, schema: str) -> bool:
        return bool(self.table_privileges(user, catalog, schema, "any_table")) or self.schema_owner(
            user, catalog, schema
        )


_NAME = r'"?([A-Za-z0-9_]+)"?'
_CREATE_TABLE = re.compile(rf"^CREATE TABLE {_NAME}\.{_NAME}\.{_NAME}")
_CREATE_VIEW = re.compile(rf"^CREATE VIEW {_NAME}\.{_NAME}\.{_NAME}")
_CREATE_SCHEMA = re.compile(rf"^CREATE SCHEMA {_NAME}\.{_NAME}")
_FROM = re.compile(rf"FROM {_NAME}\.{_NAME}\.{_NAME}")


def parse_action(sql: str) -> Action | None:
    if m := _CREATE_TABLE.match(sql):
        return Action("create_table", m[1], m[2], m[3])
    if m := _CREATE_VIEW.match(sql):
        return Action("create_view", m[1], m[2], m[3])
    if m := _CREATE_SCHEMA.match(sql):
        return Action("create_schema", m[1], m[2], None)
    if m := _FROM.search(sql):
        return Action("read", m[1], m[2], m[3])
    return None


class OfflineConnector:
    """Answers statements from RulesModel and a fixed list of tables. Used by `--offline` and by tests."""

    def __init__(self, model: RulesModel, tables: Mapping[str, Sequence[str]]) -> None:
        self.model = model
        self.tables = {schema: list(names) for schema, names in tables.items()}
        self.log: list[tuple[str, str]] = []

    def run(self, user: str, sql: str) -> list[tuple[Any, ...]]:
        self.log.append((user, sql))
        if sql == SCHEMAS_SQL:
            visible = [s for s in sorted(self.tables) if self.model.sees_schema(user, CATALOG, s)]
            return [(s,) for s in ["information_schema", *visible]]
        if sql == TABLES_SQL:
            return [
                (schema, table)
                for schema in sorted(self.tables)
                if self.model.sees_schema(user, CATALOG, schema)
                for table in sorted(self.tables[schema])
            ]
        if sql.startswith("DROP "):
            return []
        action = parse_action(sql)
        if action is None:
            raise ValueError(f"offline connector cannot read this statement: {sql}")
        if not self.model.decide(user, action):
            raise AccessDenied(f"Access Denied: {action.kind} {action.catalog}.{action.schema}.{action.table}")
        return [(1,)]


SAMPLE_TABLES: dict[str, tuple[str, ...]] = {
    "bronze": ("fdic_financials",),
    "staging": ("stg_fdic__financials",),
    "silver": ("fdic_financials",),
    "quarantine": ("fdic_financials",),
    "marts": ("fct_bank_quarter", "dim_institution"),
    "ds": ("bank_failure_features",),
    "stream": ("coinbase_trades",),
    "published": ("fct_bank_quarter", "bank_failure_features"),
}


# ---------------------------------------------------------------------------------------------- live


class TrinoConnector:
    """One Trino connection per user name (the python client sends it as X-Trino-User)."""

    def __init__(self, host: str, port: int, catalog: str = CATALOG) -> None:
        self.host, self.port, self.catalog = host, port, catalog
        self._conns: dict[str, Any] = {}

    def run(self, user: str, sql: str) -> list[tuple[Any, ...]]:
        import trino

        if user not in self._conns:
            self._conns[user] = trino.dbapi.connect(
                host=self.host, port=self.port, user=user, catalog=self.catalog
            )
        cur = self._conns[user].cursor()
        cur.execute(sql)
        return [tuple(r) for r in cur.fetchall()]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--host", default=os.getenv("TRINO_HOST", "localhost"))
    parser.add_argument("--port", type=int, default=int(os.getenv("TRINO_PORT", "8080")))
    parser.add_argument("--offline", action="store_true", help="check rules.json against the matrix; no Trino")
    parser.add_argument("--rules", type=Path, default=RULES_PATH, help="rules.json for --offline")
    parser.add_argument("--strict", action="store_true", help="fail when a check is skipped")
    args = parser.parse_args(argv)

    users = role_users()
    conn: Connector
    if args.offline:
        conn = OfflineConnector(RulesModel.load(args.rules), SAMPLE_TABLES)
    else:
        conn = TrinoConnector(args.host, args.port)
    return verify(conn, users, strict=args.strict)


if __name__ == "__main__":
    sys.exit(main())
