"""Data contract model: frozen dataclasses, stdlib only."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from typing import Any

SIMPLE_TYPES = frozenset({"string", "boolean", "int", "bigint", "double", "date", "timestamp"})
SENSITIVITIES = frozenset({"public", "internal", "confidential"})
RULE_KINDS = frozenset({"not_null", "range", "in_set", "regex", "date_format"})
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

    def __post_init__(self) -> None:
        _check_logical_type(self.logical_type)
        if self.sensitivity not in SENSITIVITIES:
            raise ValueError(f"sensitivity must be one of {sorted(SENSITIVITIES)}, got {self.sensitivity!r}")
        _check_iso_date(self.valid_from, "valid_from")
        _check_iso_date(self.valid_to, "valid_to")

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
            elif col.nullable:
                problems.append(f"primary key column must not be nullable: {key}")

        seen_rules: set[str] = set()
        for rule in self.rules:
            if rule.rule_id in seen_rules:
                problems.append(f"duplicate rule id: {rule.rule_id}")
            seen_rules.add(rule.rule_id)
            if rule.column not in by_name:
                problems.append(f"rule {rule.rule_id} references unknown column: {rule.column}")

        for col in self.columns:
            if col.is_money and col.logical_type == "double":
                problems.append(f"money column {col.name} must not be floating point (use decimal or bigint)")
            elif col.is_money and not (col.logical_type.startswith("decimal(") or col.logical_type == "bigint"):
                problems.append(f"money column {col.name} must use a decimal or bigint logical type")
            if col.valid_from and col.valid_to and col.valid_from > col.valid_to:
                problems.append(f"column {col.name} has valid_from after valid_to")
        return problems
