"""Scenario arithmetic: pay from cash, then bonds for sale, then kept bonds, whose losses then hit equity."""

from __future__ import annotations

import pandas as pd
import pytest

from ledgerflow.watch import scenario


def one(**kwargs: float) -> dict[str, pd.Series]:
    base = {"cash": 10, "afs": 20, "htm": 50, "htm_loss": 2, "equity": 10, "assets": 100, "uninsured": 60}
    return {k: pd.Series([float(v)]) for k, v in {**base, **kwargs}.items()}


@pytest.mark.parametrize(
    ("change", "share", "by_equity"),
    [
        ({"uninsured": 160}, 0.5, False),  # 80 of cash and bonds for 160
        ({"htm_loss": 9}, 0.5, True),  # equity after losses 1% of assets: only cash and bonds for sale can be used
        ({"htm_loss": 8}, 0.5, True),  # exactly 2% counts as short
        ({"htm_loss": 7.9}, 1.0, False),
        ({"uninsured": 25, "htm_loss": 9}, 1.0, False),  # never has to touch the kept bonds
        ({"htm": 0, "equity": 1, "htm_loss": 0}, 0.5, False),
    ],
)
def test_breaking_point(change: dict[str, float], share: float, by_equity: bool) -> None:
    got, short = scenario.breaking_point(**one(**change))
    assert got.iloc[0] == pytest.approx(share)
    assert bool(short.iloc[0]) is by_equity


def test_rate_rise_moves_losses_to_the_right_place() -> None:
    f = one()
    afs, htm, loss, equity = scenario.after_rate_rise(
        afs=f["afs"], htm=f["htm"], htm_loss=f["htm_loss"], equity=f["equity"], points=2, duration=5
    )
    assert (afs.iloc[0], htm.iloc[0], loss.iloc[0], equity.iloc[0]) == (18, 45, 7, 8)


def test_payload_leaves_out_banks_with_missing_figures() -> None:
    row = {"chbal": 1.0, "scaf": 1.0, "schf": 1.0, "htm_unrealized_loss": 0.0, "eqtot": 1.0, "asset": 9.0, "depuninsured": 3.0}
    frame = pd.DataFrame([{"cert": 1, **row}, {"cert": 2, **row, "schf": None}, {"cert": 3, **row, "depuninsured": 0.0}])
    assert list(scenario.payload(frame)["banks"]) == ["1"]
