"""Load the SQL templates of serving/clickhouse and render their placeholders."""

from __future__ import annotations

import re
from pathlib import Path
from string import Template

SQL_DIR = Path(__file__).resolve().parents[2] / "serving" / "clickhouse"
COLOURS = ("serving_a", "serving_b")

TABLES_FILE = "10_tables.sql"
DICTIONARIES_FILE = "20_dictionaries.sql"
LOAD_FILE = "30_load.sql"
VIEWS_FILE = "40_serving_views.sql"

_NAME_RE = re.compile(r"^-- name: ([a-z0-9_]+)\s*$")


def check_colour(database: str) -> str:
    """Validate that `database` is one of the two serving colour databases."""
    if database not in COLOURS:
        raise ValueError(f"unknown colour database: {database!r}")
    return database


def sql_string(value: str) -> str:
    """Quote a value as a ClickHouse string literal."""
    escaped = (
        value.replace("\\", "\\\\")
        .replace("'", "\\'")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
        .replace("\0", "\\0")
    )
    return f"'{escaped}'"


def parse_statements(text: str) -> dict[str, str]:
    """Split a template into named statements (`-- name: x` headers); comment lines are dropped."""
    statements: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in text.splitlines():
        header = _NAME_RE.match(line)
        if header:
            if header.group(1) in statements:
                raise ValueError(f"duplicate statement name: {header.group(1)}")
            current = statements[header.group(1)] = []
        elif current is not None and line.strip() and not line.lstrip().startswith("--"):
            current.append(line)
    if not statements:
        raise ValueError("no named statements found in SQL template")
    rendered = {
        name: "\n".join(lines).strip().removesuffix(";").rstrip()
        for name, lines in statements.items()
    }
    empty = [name for name, sql in rendered.items() if not sql]
    if empty:
        raise ValueError(f"empty statements: {', '.join(empty)}")
    return rendered


def load_statements(filename: str, sql_dir: Path = SQL_DIR) -> dict[str, str]:
    """Read and parse a named-statement SQL file from `sql_dir`."""
    return parse_statements((sql_dir / filename).read_text(encoding="utf-8"))


def render(sql: str, *, db: str, **values: str | int) -> str:
    """Fill `${...}` placeholders; a missing one raises KeyError."""
    str_values = {key: str(value) for key, value in values.items()}
    return Template(sql).substitute(db=check_colour(db), **str_values)
