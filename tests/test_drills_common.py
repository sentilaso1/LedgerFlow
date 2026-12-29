"""Unit tests with fakes for `scripts/drills/common.py`."""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path

import pytest

from scripts.drills.common import (
    REFUSE_EXIT_CODE,
    CommandResult,
    ComposeClient,
    DrillSpec,
    ExpectationError,
    TableRow,
    execute_drill,
    expect,
    format_before_after_table,
    lookup_sample,
    parse_prometheus_samples,
    validate_isolated_stream_targets,
    wait_until,
)

SAMPLE_SPEC = DrillSpec(
    name="sample_drill",
    what_it_breaks="Stops sample component.",
    expected_detection="Alert metric flips to 0.",
    restoration="Restarts sample component.",
)


class _FakeCommandRunner:
    def __init__(self, stdout: str = "") -> None:
        self.stdout = stdout
        self.calls: list[tuple[str, ...]] = []

    def run(
        self,
        args: Sequence[str],
        *,
        check: bool = True,
        timeout: float = 120.0,
    ) -> CommandResult:
        del check, timeout
        argv = tuple(str(a) for a in args)
        self.calls.append(argv)
        return CommandResult(args=argv, returncode=0, stdout=self.stdout, stderr="")


def test_execute_drill_refuses_without_yes_and_touches_nothing() -> None:
    events: list[str] = []
    out = io.StringIO()
    err = io.StringIO()

    rc = execute_drill(
        SAMPLE_SPEC,
        yes=False,
        record_before=lambda: events.append("before") or 1,
        inject_and_detect=lambda _b: events.append("inject") or [],
        restore=lambda _b: events.append("restore"),
        record_after=lambda _b: 1,
        verify_restored=lambda _b, _a: None,
        build_rows=lambda _b, _a: [],
        out=out,
        err=err,
    )

    assert rc == REFUSE_EXIT_CODE
    assert events == []
    assert "Stops sample component." in out.getvalue()
    assert "Refusing to run" in err.getvalue()
    assert "--yes" in err.getvalue()


def test_execute_drill_restores_in_finally_even_when_detection_fails() -> None:
    state = {"value": 10, "restored": False}
    out = io.StringIO()
    err = io.StringIO()

    def inject(_before: int) -> list[str]:
        state["value"] = 9
        expect(False, "expected alert did not fire")
        return []

    def restore(before: int) -> None:
        state["value"] = before
        state["restored"] = True

    rc = execute_drill(
        SAMPLE_SPEC,
        yes=True,
        record_before=lambda: state["value"],
        inject_and_detect=inject,
        restore=restore,
        record_after=lambda _b: state["value"],
        verify_restored=lambda b, a: expect(a == b, "state mismatch"),
        build_rows=lambda b, a: [TableRow("count", str(b), str(a))],
        out=out,
        err=err,
    )

    assert rc == 1
    assert state["restored"] is True
    assert state["value"] == 10
    assert "| Item  | Before | After |" in out.getvalue()
    assert "FAIL [sample_drill]: expected alert did not fire" in err.getvalue()


def test_validate_isolated_stream_targets_blocks_real_topic_and_stream_schema() -> None:
    validate_isolated_stream_targets("drill.poison.run1", "drill_poison_run1")

    for bad_topic in ("", "coinbase.matches", "trades.live", "DRILL.upper"):
        if not bad_topic.startswith("drill."):
            with pytest.raises(ValueError, match="topic"):
                validate_isolated_stream_targets(bad_topic, "drill_poison_ok")

    for bad_ns in ("stream", "silver", "drill-hyphen", "DRILL_UPPER"):
        with pytest.raises(ValueError):
            validate_isolated_stream_targets("drill.poison.ok", bad_ns)


def test_compose_client_wait_until_and_prometheus_parser(tmp_path: Path) -> None:
    fake_env = tmp_path / "sample.env"
    fake_env.write_text("COMPOSE_PROJECT_NAME=ledgerflow\n", encoding="utf-8")
    runner = _FakeCommandRunner(stdout="postgres\nspark-stream\n")
    compose = ComposeClient(
        compose_file=Path("infra/docker-compose.yml"),
        env_file=fake_env,
        runner=runner,
    )

    assert compose.is_service_running("spark-stream", profiles=("core", "stream")) is True
    assert compose.is_service_running("iceberg-rest", profiles=("core",)) is False
    compose.kill_service("spark-stream", signal_name="KILL", profiles=("core", "stream"))
    assert runner.calls[-1][-4:] == ("kill", "-s", "KILL", "spark-stream")

    # wait_until succeeds on eventual truthy return and times out deterministically via fake clock.
    now = {"t": 0.0}
    attempts = {"n": 0}

    def _eventual() -> str | None:
        attempts["n"] += 1
        return "ready" if attempts["n"] >= 3 else None

    assert (
        wait_until(
            _eventual,
            description="service ready",
            timeout_s=5.0,
            interval_s=1.0,
            clock=lambda: now["t"],
            sleep=lambda dt: now.__setitem__("t", now["t"] + dt),
        )
        == "ready"
    )

    with pytest.raises(ExpectationError, match="timed out"):
        wait_until(
            lambda: False,
            description="never true",
            timeout_s=2.0,
            interval_s=1.0,
            clock=lambda: now["t"],
            sleep=lambda dt: now.__setitem__("t", now["t"] + dt),
        )

    table = format_before_after_table([TableRow("rows", "100", "100")])
    assert "| rows | 100    | 100   |" in table

    parsed = parse_prometheus_samples(
        '# HELP m test\n# TYPE m gauge\nm{b="2",a="1"} -3.5\nplain_metric 42\n'
    )
    assert lookup_sample(parsed, "m", {"a": "1", "b": "2"}) == pytest.approx(-3.5)
    assert lookup_sample(parsed, "plain_metric") == pytest.approx(42.0)
