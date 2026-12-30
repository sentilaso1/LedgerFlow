"""What-if arithmetic: rates rise or uninsured deposits leave. Rules: docs/experiments/2026-12-30-rate-and-run-scenarios.md.

It answers what a bank would have to do with its own cash and bonds. Credit lines, pledged bonds and loan sales are not
public per bank and are not modelled, so running short means "must borrow", not "fails".
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pandas as pd

EQUITY_LINE_PCT = 2.0
DEFAULT_OUTFLOW_PCT = 40  # Basel 30-day rate for uninsured company deposits
# Value lost per point of yield, fitted on 2013. In 2022 real losses were about 30% larger than it predicts.
BOND_DURATION = 3.0
COLUMNS = ("chbal", "scaf", "schf", "htm_unrealized_loss", "eqtot", "asset", "depuninsured")


def after_rate_rise(
    *, afs: pd.Series, htm: pd.Series, htm_loss: pd.Series, equity: pd.Series, points: float, duration: float
) -> tuple[pd.Series, pd.Series, pd.Series, pd.Series]:
    """Bond values, losses outside equity, and equity after yields rise by `points` percentage points."""
    drop = min(1.0, max(0.0, points * duration / 100))
    return afs * (1 - drop), htm * (1 - drop), htm_loss + htm * drop, equity - afs * drop


def breaking_point(
    *,
    cash: pd.Series,
    afs: pd.Series,
    htm: pd.Series,
    htm_loss: pd.Series,
    equity: pd.Series,
    assets: pd.Series,
    uninsured: pd.Series,
) -> tuple[pd.Series, pd.Series]:
    """Share of uninsured deposits that can leave before the bank must borrow or is short of equity (1.0 = all of it).

    Selling any held-to-maturity bond puts the loss on all of them into equity. If equity is then at or below the line, the bank
    can only use cash and available-for-sale bonds. The second result says whether that is what stops it.
    """
    trapped = 100 * (equity - htm_loss) / assets <= EQUITY_LINE_PCT
    free = cash + afs
    usable = free.where(trapped, free + htm)
    share = (usable / uninsured).clip(lower=0.0, upper=1.0)
    return share, trapped & (share < 1.0) & (htm > 0)


def payload(frame: pd.DataFrame) -> dict[str, Any]:
    """Figures (USD thousands) of every bank that reports all of them, for the calculator in the private report."""
    complete = frame.loc[frame[list(COLUMNS)].notna().all(axis=1)]
    complete = complete.loc[(complete["depuninsured"] > 0) & (complete["asset"] > 0)]
    return {
        "duration": BOND_DURATION,
        "equity_line": EQUITY_LINE_PCT,
        "outflow": DEFAULT_OUTFLOW_PCT,
        "banks": {
            str(int(cert)): [int(v) for v in row]
            for cert, row in zip(complete["cert"], complete[list(COLUMNS)].to_numpy(dtype=float), strict=True)
        },
    }
