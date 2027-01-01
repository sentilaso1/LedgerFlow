"""The one-command path must keep the pipeline's gates and never leave a run open."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from ledgerflow import quickstart


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    dbt = tmp_path / "dbt"
    dbt.touch()
    monkeypatch.setenv("LEDGERFLOW_DBT_BIN", str(dbt))
    seen: list[list[str]] = []
    fail_on: list[str] = []

    def fake_run(command, **kwargs):
        seen.append(command)
        if any(word in command for word in fail_on) and "finish-run" not in command:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, stdout="shared_model+\n")

    monkeypatch.setattr(quickstart.subprocess, "run", fake_run)
    monkeypatch.setattr(quickstart, "ROOT", tmp_path)
    (tmp_path / "reports" / "watch").mkdir(parents=True)
    (tmp_path / "reports" / "watch" / "watchlist_2026-12-29.html").touch()
    return seen, fail_on


def position(seen: list[list[str]], word: str) -> int:
    return next(i for i, command in enumerate(seen) if word in command)


def test_checks_come_before_publish_and_held_models_are_left_out(calls) -> None:
    seen, _ = calls
    assert quickstart.main([]) == 0
    order = [position(seen, w) for w in ("start-run", "ledgerflow.ingest", "build", "record-dbt", "reconcile", "publish")]
    assert order == sorted(order)
    build = seen[position(seen, "build")]
    assert build[build.index("--exclude") + 1] == "shared_model+"
    assert "success" in seen[position(seen, "finish-run")]


def test_the_watchlist_can_be_left_for_a_separate_sealed_run(calls) -> None:
    seen, _ = calls
    assert quickstart.main(["--no-watchlist"]) == 0
    assert any("publish" in command for command in seen)
    assert not any("ledgerflow.watch" in command for command in seen)


@pytest.mark.parametrize("step", ["ledgerflow.ingest", "build", "reconcile"])
def test_a_failed_step_closes_the_run_and_publishes_nothing(calls, step: str) -> None:
    seen, fail_on = calls
    fail_on.append(step)
    assert quickstart.main([]) == 1
    assert sum(step in command for command in seen) == (2 if step == "build" else 1)
    assert not any("publish" in command for command in seen)
    assert "failed" in seen[-1] and "finish-run" in seen[-1]


def test_the_build_gets_one_second_try_and_no_third(calls, monkeypatch) -> None:
    seen, _ = calls
    fake, builds = quickstart.subprocess.run, []

    def first_build_fails(command, **kwargs):
        if "build" in command:
            builds.append(command)
            if len(builds) == 1:
                seen.append(command)
                raise subprocess.CalledProcessError(1, command)
        return fake(command, **kwargs)

    monkeypatch.setattr(quickstart.subprocess, "run", first_build_fails)
    assert quickstart.main(["--no-watchlist"]) == 0
    assert len(builds) == 2 and "success" in seen[-1]


def test_missing_dbt_is_explained_before_anything_runs(calls, monkeypatch, capsys) -> None:
    seen, _ = calls
    monkeypatch.delenv("LEDGERFLOW_DBT_BIN")
    assert quickstart.main([]) == 1
    assert not seen
    assert "step 2 of the setup guide" in capsys.readouterr().err
