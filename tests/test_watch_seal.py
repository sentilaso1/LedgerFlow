"""The sealed forecast: one entry per quarter, never replaced, and it detects an edited list."""

import json

from ledgerflow.watch.seal import FORECASTS_FILE, seal_forecast, verify_forecast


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
