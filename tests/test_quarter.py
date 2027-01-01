from __future__ import annotations

import json
from datetime import date

import pytest

from ledgerflow import quarter
from ledgerflow.watch import seal

BANKS = {"20260930": 4283, "20261231": 4250}


@pytest.mark.parametrize(
    ("banks", "sealed", "today", "state"),
    [
        ({"20260630": 4300, "20260930": 4283}, ["2026-12-29"], date(2027, 1, 1), "sealed"),
        (BANKS, ["2026-12-29"], date(2027, 2, 25), "ready"),
        ({**BANKS, "20261231": 2000}, ["2026-12-29"], date(2027, 2, 20), "partial"),
        (BANKS, ["2026-12-29"], date(2027, 3, 31), "late"),
    ],
)
def test_state_of_the_newest_quarter(banks, sealed, today, state) -> None:
    found = quarter.quarter_state(banks, sealed, today)
    assert found["state"] == state
    if state == "ready":
        assert found["list_day"] == "2027-03-31" and found["days_left"] == 34


@pytest.fixture
def ready(tmp_path, monkeypatch):
    """A preview as `prepare` leaves it, in a scratch folder."""
    public, preview = tmp_path / "watch", tmp_path / "preview"
    public.mkdir(), preview.mkdir()
    (preview / "watchlist_2027-03-31.csv").write_text("rank\n1\n")
    (preview / "all_banks_2027-03-31.csv").write_text("chance_of_failing_within_12_months_pct\n50\n25\n")
    monkeypatch.setattr(quarter, "PUBLIC_DIR", public)
    monkeypatch.setattr(quarter, "PREVIEW_DIR", preview)
    monkeypatch.setattr(seal, "code_commit", lambda: "c1")
    monkeypatch.setattr(quarter, "published_snapshots", lambda: "s1")
    results = {"backtest": {"headline_caught_since_2014": 44, "headline_failed_since_2014": 58}}
    text, marks = quarter.preview_summary(results, results, {"banks_scored": 2, "expected_failures_within_12m": 0.7}, preview, "c1")
    assert "| 44 of 58 | 44 of 58 |" in text and "| 0.70 | 0.75 |" in text
    (preview / "marks.json").write_text(json.dumps({**marks, "snapshots": "s1"}))
    return public, preview


def fake_run(public, sha, log):
    def run(command):
        log.append(command)
        if "--seal" in command:
            (public / seal.FORECASTS_FILE).write_text(json.dumps([{"as_of_date": "2027-03-31", "watchlist_sha256": sha}]))

    return run


def test_approve_seals_scores_and_commits_but_pushes_only_when_told(ready) -> None:
    public, preview = ready
    log: list[list[str]] = []
    assert quarter.approve(fake_run(public, seal.file_sha256(preview / "watchlist_2027-03-31.csv"), log), push=False) == 0
    assert [c[-1] for c in log[:4]] == ["--seal", "score", "demo", "check"]
    assert log[4] == ["git", "add", "docs/watch", "docs/demo"] and ["git", "push"] not in log
    with pytest.raises(RuntimeError, match="no preview"):
        quarter.approve(lambda c: None, push=True)


def test_approve_commits_nothing_when_another_list_was_sealed(ready) -> None:
    log: list[list[str]] = []
    with pytest.raises(RuntimeError, match="not the one in the preview"):
        quarter.approve(fake_run(ready[0], "other", log), push=True)
    assert len(log) == 1


@pytest.mark.parametrize(("what", "value"), [("commit", "c2"), ("snapshots", "s2")])
def test_approve_refuses_when_code_or_data_changed(ready, what, value) -> None:
    path = ready[1] / "marks.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), what: value}))
    with pytest.raises(RuntimeError, match="changed since the preview"):
        quarter.approve(lambda c: pytest.fail("nothing may run"), push=False)


def test_prepare_does_nothing_without_a_new_quarter(monkeypatch) -> None:
    monkeypatch.setattr(quarter, "current_state", lambda: {"state": "sealed", "text": ""})
    assert quarter.prepare(lambda c: pytest.fail("nothing may run")) == 1
