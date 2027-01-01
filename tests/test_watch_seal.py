"""The sealed forecast: one entry per quarter, never replaced, and it detects an edited list."""

import json
import subprocess

import pytest

from ledgerflow.watch.seal import (
    FORECASTS_FILE,
    check_quarter_is_complete,
    code_commit,
    seal_forecast,
    verify_forecast,
)


def test_seal_once_and_detect_edits(tmp_path) -> None:
    csv = tmp_path / "watchlist.csv"
    public = tmp_path / "public"
    csv.write_text("cert,name\n1,Some Operating Bank\n", encoding="utf-8")
    entry = {"as_of_date": "2026-12-29", "banks_scored": 4283}

    assert seal_forecast(csv, public, entry) is True
    assert verify_forecast(csv, public, "2026-12-29") is True
    assert "Some Operating Bank" not in (public / FORECASTS_FILE).read_text(encoding="utf-8")

    csv.write_text("cert,name\n2,Another Bank\n", encoding="utf-8")
    assert verify_forecast(csv, public, "2026-12-29") is False
    assert seal_forecast(csv, public, entry) is False
    assert len(json.loads((public / FORECASTS_FILE).read_text(encoding="utf-8"))) == 1


def _git(root, *args: str) -> str:
    who = ["-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    return subprocess.run(["git", *who, *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def test_a_seal_names_the_commit_and_refuses_code_outside_one(tmp_path) -> None:
    with pytest.raises(RuntimeError, match="needs the git repository"):
        code_commit(tmp_path / "missing")
    code = tmp_path / "ledgerflow" / "model.py"
    code.parent.mkdir()
    code.write_text("a = 1\n", encoding="utf-8")
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "add", ".")
    _git(tmp_path, "commit", "-q", "-m", "one")
    (tmp_path / "notes.txt").write_text("not code\n", encoding="utf-8")
    assert code_commit(tmp_path) == _git(tmp_path, "rev-parse", "HEAD")
    code.write_text("a = 2\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="commit the code before sealing"):
        code_commit(tmp_path)


def test_a_quarter_published_in_part_is_not_sealed() -> None:
    check_quarter_is_complete(4283, 4312)
    with pytest.raises(RuntimeError, match="not published all reports"):
        check_quarter_is_complete(3100, 4283)
