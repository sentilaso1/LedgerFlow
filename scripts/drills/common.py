"""Shared safety gates, Docker Compose helpers, polling, and Before/After reporting for failure drills."""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TextIO, TypeVar

from ledgerflow.ops.domains import SCHEMA_STREAM, check_ident
from ledgerflow.stream import DEFAULT_KAFKA_TOPIC

REFUSE_EXIT_CODE = 2
T = TypeVar("T")

_PROM_LINE_RE = re.compile(
    r"^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{([^}]*)\})?\s+([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)$"
)
_PROM_LABEL_RE = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:\\.|[^"\\])*)"')


class ExpectationError(AssertionError):
    """Raised when a drill detection or restoration expectation does not hold."""


@dataclass(frozen=True)
class DrillSpec:
    name: str
    what_it_breaks: str
    expected_detection: str
    restoration: str


@dataclass(frozen=True)
class TableRow:
    item: str
    before: str
    after: str


@dataclass(frozen=True)
class CommandResult:
    args: tuple[str, ...]
    returncode: int
    stdout: str
    stderr: str


class CommandRunner(Protocol):
    """Subprocess execution interface injectable in unit tests."""

    def run(
        self,
        args: Sequence[str],
        *,
        check: bool = True,
        timeout: float = 120.0,
    ) -> CommandResult: ...


class SubprocessCommandRunner:
    """Default `subprocess.run` implementation of `CommandRunner`."""

    def run(
        self,
        args: Sequence[str],
        *,
        check: bool = True,
        timeout: float = 120.0,
    ) -> CommandResult:
        argv = tuple(str(a) for a in args)
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        res = CommandResult(
            args=argv,
            returncode=completed.returncode,
            stdout=completed.stdout,
            stderr=completed.stderr,
        )
        if check and res.returncode != 0:
            detail = (res.stderr or res.stdout).strip()
            raise RuntimeError(f"command {argv!r} exited {res.returncode}: {detail}")
        return res


class ComposeClient:
    """Wrapper around `docker compose` for starting, stopping, and inspecting services."""

    def __init__(
        self,
        *,
        compose_file: Path = Path("infra/docker-compose.yml"),
        env_file: Path = Path(".env"),
        runner: CommandRunner | None = None,
    ) -> None:
        self.compose_file = compose_file
        self.env_file = env_file
        self.runner = runner or SubprocessCommandRunner()

    def base_args(self, profiles: Sequence[str] = ()) -> list[str]:
        cmd = ["docker", "compose"]
        if self.env_file.is_file():
            cmd.extend(["--env-file", str(self.env_file)])
        cmd.extend(["-f", str(self.compose_file)])
        for prof in profiles:
            cmd.extend(["--profile", prof])
        return cmd

    def exec_compose(
        self,
        subargs: Sequence[str],
        *,
        profiles: Sequence[str] = (),
        check: bool = True,
        timeout: float = 120.0,
    ) -> CommandResult:
        return self.runner.run(
            [*self.base_args(profiles), *subargs],
            check=check,
            timeout=timeout,
        )

    def is_service_running(self, service: str, *, profiles: Sequence[str] = ()) -> bool:
        res = self.exec_compose(
            ["ps", "--status", "running", "--services"],
            profiles=profiles,
            check=True,
        )
        running = {line.strip() for line in res.stdout.splitlines() if line.strip()}
        return service in running

    def stop_service(self, service: str, *, profiles: Sequence[str] = ()) -> None:
        self.exec_compose(["stop", service], profiles=profiles, check=True)

    def start_service(self, service: str, *, profiles: Sequence[str] = ()) -> None:
        self.exec_compose(["start", service], profiles=profiles, check=True)

    def kill_service(
        self,
        service: str,
        *,
        signal_name: str = "KILL",
        profiles: Sequence[str] = (),
    ) -> None:
        self.exec_compose(["kill", "-s", signal_name, service], profiles=profiles, check=True)


def expect(condition: bool, message: str) -> None:
    """Assert `condition`, raising `ExpectationError(message)` when false."""
    if not condition:
        raise ExpectationError(message)


def wait_until(
    predicate: Callable[[], T | None | bool],
    *,
    description: str,
    timeout_s: float = 60.0,
    interval_s: float = 1.0,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> T:
    """Poll `predicate` until it returns a truthy value or fail with `ExpectationError`."""
    if timeout_s <= 0:
        raise ValueError("timeout_s must be > 0")
    if interval_s < 0:
        raise ValueError("interval_s must be >= 0")

    deadline = clock() + timeout_s
    last_exc: Exception | None = None
    while True:
        try:
            val = predicate()
            if val:
                return val  # type: ignore[return-value]
        except Exception as exc:
            last_exc = exc
        if clock() >= deadline:
            suffix = f" (last error: {last_exc})" if last_exc is not None else ""
            raise ExpectationError(f"timed out after {timeout_s:.1f}s waiting for {description}{suffix}")
        sleep(interval_s)


def validate_isolated_stream_targets(topic: str, namespace: str) -> None:
    """Reject any poison-message drill target that could touch real streaming data."""
    clean_topic = topic.strip()
    clean_ns = namespace.strip()
    if not clean_topic or clean_topic == DEFAULT_KAFKA_TOPIC or not clean_topic.startswith("drill."):
        raise ValueError(
            f"poison drill topic must start with 'drill.' and never equal {DEFAULT_KAFKA_TOPIC!r}; "
            f"got {topic!r}"
        )
    check_ident(clean_ns)
    if clean_ns == SCHEMA_STREAM or not clean_ns.startswith("drill_"):
        raise ValueError(
            f"poison drill STREAM_NAMESPACE must start with 'drill_' and never equal {SCHEMA_STREAM!r}; "
            f"got {namespace!r}"
        )


def parse_prometheus_samples(
    text: str,
) -> dict[tuple[str, tuple[tuple[str, str], ...]], float]:
    """Parse Prometheus exposition lines into `(metric_name, sorted_labels) -> float`."""
    samples: dict[tuple[str, tuple[tuple[str, str], ...]], float] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        match = _PROM_LINE_RE.match(line)
        if match is None:
            continue
        name, raw_labels, raw_val = match.groups()
        labels: list[tuple[str, str]] = []
        if raw_labels:
            for lbl_match in _PROM_LABEL_RE.finditer(raw_labels):
                k, v = lbl_match.groups()
                unescaped = v.replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
                labels.append((k, unescaped))
        labels.sort(key=lambda item: item[0])
        samples[(name, tuple(labels))] = float(raw_val)
    return samples


def lookup_sample(
    samples: dict[tuple[str, tuple[tuple[str, str], ...]], float],
    name: str,
    labels: dict[str, str] | None = None,
) -> float | None:
    """Look up a single metric sample by name and exact label dictionary."""
    key_labels = tuple(sorted((labels or {}).items()))
    return samples.get((name, key_labels))


def format_before_after_table(rows: Sequence[TableRow]) -> str:
    """Format an aligned Markdown-compatible Before/After comparison table."""
    headers = ("Item", "Before", "After")
    w_item = max([len(headers[0]), *(len(r.item) for r in rows)])
    w_before = max([len(headers[1]), *(len(r.before) for r in rows)])
    w_after = max([len(headers[2]), *(len(r.after) for r in rows)])

    lines = [
        f"| {headers[0]:<{w_item}} | {headers[1]:<{w_before}} | {headers[2]:<{w_after}} |",
        f"| {'-' * w_item} | {'-' * w_before} | {'-' * w_after} |",
    ]
    for row in rows:
        lines.append(
            f"| {row.item:<{w_item}} | {row.before:<{w_before}} | {row.after:<{w_after}} |"
        )
    return "\n".join(lines)


def build_drill_arg_parser(spec: DrillSpec) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=f"python scripts/drills/{spec.name}.py",
        description=f"{spec.what_it_breaks} Expected detection: {spec.expected_detection}",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="confirm running this failure drill against the local stack",
    )
    parser.add_argument(
        "--compose-file",
        type=Path,
        default=Path("infra/docker-compose.yml"),
        help="path to Docker Compose file (default: infra/docker-compose.yml)",
    )
    parser.add_argument(
        "--env-file",
        type=Path,
        default=Path(".env"),
        help="path to .env file (default: .env)",
    )
    return parser


StateT = TypeVar("StateT")


def execute_drill(
    spec: DrillSpec,
    *,
    yes: bool,
    record_before: Callable[[], StateT],
    inject_and_detect: Callable[[StateT], list[str]],
    restore: Callable[[StateT], None],
    record_after: Callable[[StateT], StateT],
    verify_restored: Callable[[StateT, StateT], None],
    build_rows: Callable[[StateT, StateT], Sequence[TableRow]],
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    """Run a failure drill with a mandatory `--yes` guard and `finally:` restoration."""
    stdout = out if out is not None else sys.stdout
    stderr = err if err is not None else sys.stderr

    stdout.write(f"== Drill: {spec.name} ==\n")
    stdout.write(f"Breaks:             {spec.what_it_breaks}\n")
    stdout.write(f"Expected detection: {spec.expected_detection}\n")
    stdout.write(f"Restores:           {spec.restoration}\n")
    stdout.flush()

    if not yes:
        stderr.write(f"Refusing to run drill {spec.name!r} without --yes.\n")
        stderr.flush()
        return REFUSE_EXIT_CODE

    before = record_before()
    detections: list[str] = []
    after: StateT | None = None
    drill_error: Exception | None = None
    restore_error: Exception | None = None

    try:
        detections = inject_and_detect(before)
    except Exception as exc:
        drill_error = exc
    finally:
        try:
            restore(before)
            after = record_after(before)
            verify_restored(before, after)
        except Exception as exc:
            restore_error = exc

    for note in detections:
        stdout.write(f"  detected: {note}\n")

    if after is not None:
        rows = list(build_rows(before, after))
        if rows:
            stdout.write("\n" + format_before_after_table(rows) + "\n")

    primary_error = drill_error or restore_error
    if primary_error is not None:
        if drill_error is not None and restore_error is not None:
            stderr.write(
                f"FAIL [{spec.name}]: {drill_error}; restore also failed: {restore_error}\n"
            )
        else:
            stderr.write(f"FAIL [{spec.name}]: {primary_error}\n")
        stderr.flush()
        return 1

    stdout.write(f"PASS [{spec.name}]\n")
    stdout.flush()
    return 0
