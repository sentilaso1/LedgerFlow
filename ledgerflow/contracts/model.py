"""Data contract model: frozen dataclasses, stdlib only."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

SIMPLE_TYPES = frozenset({"string", "boolean", "int", "bigint", "double", "date", "timestamp"})
SENSITIVITIES = frozenset({"public", "internal", "confidential"})
RULE_KINDS = frozenset({"not_null", "range", "in_set", "regex", "date_format", "castable", "expression"})
# Source date layouts a date_format rule may declare (strftime notation). Day and month may be unpadded.
DATE_FORMATS = frozenset({"%Y%m%d", "%m/%d/%Y", "%Y-%m-%d", "%Y-%m-%dT%H:%M:%S"})
SEVERITIES = frozenset({"reject", "warn"})

_DECIMAL_RE = re.compile(r"^decimal\((\d+),\s*(\d+)\)$")
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MONEY_UNIT_RE = re.compile(r"\b(USD|EUR|GBP|JPY|dollars?)\b", re.IGNORECASE)


def _check_logical_type(logical_type: str) -> None:
    if logical_type in SIMPLE_TYPES:
        return
    match = _DECIMAL_RE.match(logical_type)
    if match is None:
        raise ValueError(f"unsupported logical_type: {logical_type!r}")
    precision, scale = int(match.group(1)), int(match.group(2))
    if not 1 <= precision <= 38:
        raise ValueError(f"decimal precision must be 1..38, got {precision}")
    if not 0 <= scale <= precision:
        raise ValueError(f"decimal scale must be 0..precision, got {scale} for precision {precision}")


def _check_iso_date(value: str | None, label: str) -> None:
    if value is None:
        return
    try:
        if not _ISO_DATE_RE.match(value):
            raise ValueError(value)
        date.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"{label} must be an ISO date (YYYY-MM-DD), got {value!r}") from exc


def _check_rule_params(rule: Rule, col: Column) -> list[str]:
    params = rule.params or {}
    label = f"rule {rule.rule_id}"
    if rule.kind == "date_format":
        if col.logical_type != "date":
            return [f"{label}: date_format needs a date column, {col.name} is {col.logical_type}"]
        if params.get("format") not in DATE_FORMATS:
            return [f"{label}: format must be one of {sorted(DATE_FORMATS)}, got {params.get('format')!r}"]
    elif rule.kind == "castable":
        if col.logical_type == "string":
            return [f"{label}: castable is pointless on string column {col.name}"]
    elif rule.kind == "expression":
        if not isinstance(params.get("sql"), str) or not params["sql"].strip():
            return [f"{label}: expression needs params.sql"]
    elif rule.kind == "range":
        if "min" not in params and "max" not in params:
            return [f"{label}: range needs params.min and/or params.max"]
    elif rule.kind == "in_set":
        if not params.get("values"):
            return [f"{label}: in_set needs a non-empty params.values"]
    elif rule.kind == "regex" and not isinstance(params.get("pattern"), str):
        return [f"{label}: regex needs params.pattern"]
    return []


@dataclass(frozen=True)
class Source:
    publisher: str
    url: str
    access_notes: str
    license_notes: str


@dataclass(frozen=True)
class Column:
    name: str
    logical_type: str
    nullable: bool
    description: str
    sensitivity: str = "public"
    unit: str | None = None
    valid_from: str | None = None
    valid_to: str | None = None
    source: str | None = None  # source field name; defaults to the upper-cased column name
    derived: str | None = None  # Trino expression over typed columns; the column then has no source field

    def __post_init__(self) -> None:
        _check_logical_type(self.logical_type)
        if self.sensitivity not in SENSITIVITIES:
            raise ValueError(f"sensitivity must be one of {sorted(SENSITIVITIES)}, got {self.sensitivity!r}")
        _check_iso_date(self.valid_from, "valid_from")
        _check_iso_date(self.valid_to, "valid_to")

    @property
    def source_field(self) -> str:
        return self.source or self.name.upper()

    @property
    def bronze_column(self) -> str:
        """Bronze stores every source field as a string column named in lower case."""
        return self.source_field.lower()

    @property
    def is_money(self) -> bool:
        return self.unit is not None and _MONEY_UNIT_RE.search(self.unit) is not None


@dataclass(frozen=True)
class Rule:
    rule_id: str
    description: str
    column: str
    kind: str
    params: dict[str, Any] | None = None
    severity: str = "reject"

    def __post_init__(self) -> None:
        if self.kind not in RULE_KINDS:
            raise ValueError(f"rule kind must be one of {sorted(RULE_KINDS)}, got {self.kind!r}")
        if self.severity not in SEVERITIES:
            raise ValueError(f"severity must be one of {sorted(SEVERITIES)}, got {self.severity!r}")


@dataclass(frozen=True)
class Invariant:
    """A cross-row or cross-table reconciliation, checked later in SQL/dbt."""

    invariant_id: str
    description: str
    sql_hint: str


@dataclass(frozen=True)
class Contract:
    name: str
    domain: str
    description: str
    source: Source
    grain: str
    primary_key: tuple[str, ...]
    columns: tuple[Column, ...]
    rules: tuple[Rule, ...]
    invariants: tuple[Invariant, ...]
    owner: str
    freshness_sla_hours: int
    # Bronze strings that mean "no value" besides the empty string (Fiscal Data writes the text "null").
    null_tokens: tuple[str, ...] = ()
    # Primary key columns that may be NULL (compared as equal when deduplicating), for example the start
    # of an instant period. Every other primary key column must be non-nullable.
    nullable_key: tuple[str, ...] = ()

    def validate(self) -> list[str]:
        """Return a list of problems; empty when the contract is valid."""
        problems: list[str] = []
        by_name: dict[str, Column] = {}
        for col in self.columns:
            if col.name in by_name:
                problems.append(f"duplicate column name: {col.name}")
            by_name.setdefault(col.name, col)

        for key in self.primary_key:
            col = by_name.get(key)
            if col is None:
                problems.append(f"primary key column does not exist: {key}")
            elif col.nullable and key not in self.nullable_key:
                problems.append(f"primary key column must not be nullable: {key}")

        problems.extend(
            f"nullable_key column is not in the primary key: {k}" for k in self.nullable_key if k not in self.primary_key
        )

        seen_rules: set[str] = set()
        for rule in self.rules:
            if rule.rule_id in seen_rules:
                problems.append(f"duplicate rule id: {rule.rule_id}")
            seen_rules.add(rule.rule_id)
            col = by_name.get(rule.column)
            if col is None:
                problems.append(f"rule {rule.rule_id} references unknown column: {rule.column}")
            else:
                problems.extend(_check_rule_params(rule, col))
        sources = [c.source_field for c in self.columns if c.derived is None]
        problems.extend(f"duplicate source field: {s}" for s in sorted({s for s in sources if sources.count(s) > 1}))

        dated = {r.column for r in self.rules if r.kind == "date_format"}
        for col in self.columns:
            if col.logical_type == "date" and col.name not in dated:
                problems.append(f"date column {col.name} needs a date_format rule to declare its source layout")
            if col.is_money and col.logical_type == "double":
                problems.append(f"money column {col.name} must not be floating point (use decimal or bigint)")
            elif col.is_money and not (col.logical_type.startswith("decimal(") or col.logical_type == "bigint"):
                problems.append(f"money column {col.name} must use a decimal or bigint logical type")
            if col.valid_from and col.valid_to and col.valid_from > col.valid_to:
                problems.append(f"column {col.name} has valid_from after valid_to")
        return problems
