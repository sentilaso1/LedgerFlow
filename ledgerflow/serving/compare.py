"""Pure logic: colour choice, value normalisation, result comparison and percentiles."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from ledgerflow.serving.schema import COLOURS, check_colour

_LIVE_RE = re.compile(r"\b(serving_[ab])\.")
_NUMBER_RE = re.compile(r"^-?\d+(\.\d+)?$")
_DATETIME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}:\d{2})(\.\d+)?$")


def parse_live_colour(view_definition: str | None) -> str | None:
    """The colour database a `serving` view reads from, or None before the first build."""
    match = _LIVE_RE.search((view_definition or "").replace("`", ""))
    return match.group(1) if match else None


def idle_colour(live: str | None) -> str:
    """Return the inactive colour database to rebuild next."""
    if live is None:
        return COLOURS[0]
    return COLOURS[1 - COLOURS.index(check_colour(live))]


def normalise(value: Any) -> str | None:
    """One text form for a value from Trino (typed) or ClickHouse (string)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        raise TypeError("floating point values are not compared: cast to decimal in SQL")
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc).replace(tzinfo=None)
        value = value.isoformat(sep=" ")
    elif isinstance(value, date):
        value = value.isoformat()
    elif isinstance(value, (int, Decimal)):
        value = format(Decimal(value), "f")
    text = str(value)
    moment = _DATETIME_RE.match(text)
    if moment:
        fraction = (moment.group(2) or "").rstrip("0").rstrip(".")
        return moment.group(1).replace("T", " ") + fraction
    if _NUMBER_RE.match(text):
        if "." in text:
            text = text.rstrip("0").rstrip(".")
        return "0" if text == "-0" else text
    return text


def normalise_rows(rows: Sequence[Sequence[Any]]) -> list[tuple[str | None, ...]]:
    """Normalise each cell of a result set into canonical strings (or None)."""
    return [tuple(normalise(value) for value in row) for row in rows]


@dataclass(frozen=True)
class CheckResult:
    name: str
    ok: bool
    detail: str

    def line(self) -> str:
        return f"{'OK  ' if self.ok else 'FAIL'} {self.name}: {self.detail}"


def compare_rows(
    name: str,
    expected: Sequence[Sequence[Any]],
    actual: Sequence[Sequence[Any]],
    *,
    require_rows: bool = True,
) -> CheckResult:
    """Order-independent equality of two results (expected: Trino, actual: ClickHouse)."""
    left, right = normalise_rows(expected), normalise_rows(actual)

    def key(row: tuple[str | None, ...]) -> tuple[tuple[bool, str], ...]:
        return tuple((value is not None, value or "") for value in row)

    left.sort(key=key)
    right.sort(key=key)
    if require_rows and not left:
        return CheckResult(name, False, "Trino returned no rows, nothing was compared")
    if left == right:
        return CheckResult(name, True, f"{len(left)} row(s) equal")
    if len(left) != len(right):
        return CheckResult(name, False, f"row count differs: trino={len(left)} clickhouse={len(right)}")
    differing = [(a, b) for a, b in zip(left, right) if a != b]
    first_trino, first_clickhouse = differing[0]
    detail = f"{len(differing)} row(s) differ; first: trino={first_trino} clickhouse={first_clickhouse}"
    return CheckResult(name, False, detail)


def percentile(samples: Sequence[float], percent: float) -> float:
    """Nearest-rank percentile."""
    if not samples:
        raise ValueError("no samples")
    if not 0 < percent <= 100:
        raise ValueError(f"percent must be in (0, 100], got {percent}")
    ordered = sorted(samples)
    return ordered[math.ceil(percent / 100 * len(ordered)) - 1]
