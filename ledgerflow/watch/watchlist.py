"""Latest-quarter watchlist builder, tiers, peer standouts, and quarter-over-quarter changes.

Standout facts describe what stands out relative to peers in the same asset-size group;
they do not explain the model score.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pandas as pd

REVIEW_RANK_CUTOFF = 25
MONITOR_RANK_CUTOFF = 100
STANDOUT_TAIL_PCT = 0.05
MAX_STANDOUTS = 3

ASSET_100M_THOUSANDS = 100_000.0
ASSET_1B_THOUSANDS = 1_000_000.0
ASSET_10B_THOUSANDS = 10_000_000.0

STANDOUT_SPECS: tuple[tuple[str, str, str], ...] = (
    ("equity_to_assets_pct", "low", "Equity/assets"),
    ("noncurrent_assets_to_assets_pct", "high", "Noncurrent assets"),
    ("roa", "low", "ROA"),
    ("ntlnlsr", "high", "Net charge-offs"),
    ("asset_growth_1y_pct", "high", "1y asset growth"),
    ("net_loans_to_deposits_pct", "high", "Loans/deposits"),
    ("coredep_to_assets_pct", "low", "Core deposits/assets"),
    ("adjusted_equity_to_assets_pct", "low", "Adjusted equity/assets"),
)


def assign_tier(score_rank: int, run_risk_flag: bool) -> str:
    """Assign watchlist tier from `score_rank` and `run_risk_flag`."""
    if int(score_rank) <= REVIEW_RANK_CUTOFF or bool(run_risk_flag):
        return "review"
    if int(score_rank) <= MONITOR_RANK_CUTOFF:
        return "monitor"
    return "none"


def assign_tiers(score_ranks: pd.Series, run_risk_flags: pd.Series) -> pd.Series:
    """Vectorized watchlist tier assignment (`review`, `monitor`, `none`)."""
    import numpy as np
    import pandas as pd

    ranks = pd.to_numeric(score_ranks, errors="raise").to_numpy()
    flags = run_risk_flags.fillna(False).astype(bool).to_numpy()
    tiers = np.where(
        (ranks <= REVIEW_RANK_CUTOFF) | flags,
        "review",
        np.where(ranks <= MONITOR_RANK_CUTOFF, "monitor", "none"),
    )
    return pd.Series(tiers, index=score_ranks.index, dtype="object")


def assign_flagged_by(score_rank: int, run_risk_flag: bool) -> str:
    """Identify which lens (`model`, `run_risk`, or `both`) put a bank on the watchlist."""
    model_flagged = int(score_rank) <= MONITOR_RANK_CUTOFF
    risk_flagged = bool(run_risk_flag)
    if model_flagged and risk_flagged:
        return "both"
    if risk_flagged:
        return "run_risk"
    if model_flagged:
        return "model"
    return ""


def peer_size_group(asset_thousands: float | None) -> str | None:
    """Map total assets (in USD thousands) to one of the four peer size buckets."""
    import math

    if asset_thousands is None or math.isnan(float(asset_thousands)):
        return None
    val = float(asset_thousands)
    if val < ASSET_100M_THOUSANDS:
        return "<100M"
    if val < ASSET_1B_THOUSANDS:
        return "100M-1B"
    if val < ASSET_10B_THOUSANDS:
        return "1B-10B"
    return ">=10B"


def _resolve_assets_thousands(df: pd.DataFrame) -> pd.Series:
    """Return total assets in USD thousands, falling back to `10 ** log10_asset` when needed."""
    import numpy as np
    import pandas as pd

    if "asset" in df.columns:
        assets = pd.to_numeric(df["asset"], errors="coerce").astype(np.float64)
    else:
        assets = pd.Series(np.nan, index=df.index, dtype=np.float64)
    if "log10_asset" in df.columns:
        approx = np.power(10.0, pd.to_numeric(df["log10_asset"], errors="coerce").astype(np.float64))
        assets = assets.where(assets.notna(), approx)
    return assets


def compute_standouts(latest_df: pd.DataFrame) -> pd.Series:
    """Compute up to 3 peer-group worst-5% standout facts per bank, worst percentile first.

    These facts describe what stands out relative to size peers; they do not explain the model score.
    """
    import pandas as pd

    assets = _resolve_assets_thousands(latest_df)
    groups = assets.map(lambda v: peer_size_group(None if pd.isna(v) else float(v)))

    candidates: dict[int, list[tuple[float, int, str]]] = {idx: [] for idx in range(len(latest_df))}
    work = latest_df.reset_index(drop=True)
    group_series = groups.reset_index(drop=True)

    for grp_name in ("<100M", "100M-1B", "1B-10B", ">=10B"):
        grp_mask = group_series == grp_name
        if not bool(grp_mask.any()):
            continue
        grp_sub = work.loc[grp_mask]
        for metric_idx, (col, direction, label) in enumerate(STANDOUT_SPECS):
            if col not in grp_sub.columns:
                continue
            vals = pd.to_numeric(grp_sub[col], errors="coerce").dropna()
            n_valid = len(vals)
            if n_valid == 0:
                continue
            median_val = float(vals.median())
            ascending = direction == "low"
            ranks = vals.rank(method="max", ascending=ascending)  # a value shared by many is no standout
            # Exact worst-5% check (`rank / n <= 0.05` <-> `20 * rank <= n`).
            worst_mask = (ranks * 20.0) <= float(n_valid)
            for row_pos in vals.index[worst_mask].tolist():
                val = float(vals.loc[row_pos])
                pct = float(ranks.loc[row_pos]) / float(n_valid)
                fact = f"{label} {val:.2f}% (peer median {median_val:.2f}%)"
                candidates[int(row_pos)].append((pct, metric_idx, fact))

    out: list[str] = []
    for pos in range(len(work)):
        items = sorted(candidates[pos], key=lambda t: (t[0], t[1]))[:MAX_STANDOUTS]
        out.append("; ".join(item[2] for item in items))
    return pd.Series(out, index=latest_df.index, dtype="object")


def build_watchlist(scored_df: pd.DataFrame) -> pd.DataFrame:
    """Build the latest-quarter watchlist with tiers, lens attribution, standouts, and rank deltas.

    Standout facts describe what stands out relative to peers; they do not explain the model score.
    """
    import numpy as np
    import pandas as pd

    if scored_df.empty:
        raise ValueError("cannot build watchlist from an empty scored frame")

    df = scored_df.copy()
    df["as_of_date"] = pd.to_datetime(df["as_of_date"]).dt.date
    df["cert"] = pd.to_numeric(df["cert"], errors="raise").astype(np.int64)
    df["score_rank"] = pd.to_numeric(df["score_rank"], errors="raise").astype(np.int32)
    if "run_risk_flag" in df.columns:
        df["run_risk_flag"] = df["run_risk_flag"].fillna(False).astype(bool)
    else:
        df["run_risk_flag"] = False

    unique_dates = sorted(df["as_of_date"].unique())
    latest_date = unique_dates[-1]
    prev_date = unique_dates[-2] if len(unique_dates) >= 2 else None

    latest = df.loc[df["as_of_date"] == latest_date].copy().reset_index(drop=True)
    latest["asset"] = _resolve_assets_thousands(latest)
    latest["peer_group"] = latest["asset"].map(lambda v: peer_size_group(None if pd.isna(v) else float(v)))
    latest["tier"] = assign_tiers(latest["score_rank"], latest["run_risk_flag"])
    latest["standout"] = compute_standouts(latest)

    if prev_date is not None:
        prev = df.loc[df["as_of_date"] == prev_date, ["cert", "score_rank", "run_risk_flag"]].copy()
        prev["prev_tier"] = assign_tiers(prev["score_rank"], prev["run_risk_flag"])
        prev_rank_map = dict(zip(prev["cert"].tolist(), prev["score_rank"].tolist(), strict=True))
        prev_on_list_map = {
            int(cert): (tier != "none")
            for cert, tier in zip(prev["cert"].tolist(), prev["prev_tier"].tolist(), strict=True)
        }
        prior_ranks = [prev_rank_map.get(int(c)) for c in latest["cert"].tolist()]
        latest["prior_score_rank"] = pd.Series(prior_ranks, index=latest.index, dtype="Int64")
        latest["rank_change"] = latest["prior_score_rank"] - latest["score_rank"].astype("Int64")
        latest["new_on_list"] = [not prev_on_list_map.get(int(c), False) for c in latest["cert"].tolist()]
    else:
        latest["prior_score_rank"] = pd.Series([pd.NA] * len(latest), index=latest.index, dtype="Int64")
        latest["rank_change"] = pd.Series([pd.NA] * len(latest), index=latest.index, dtype="Int64")
        latest["new_on_list"] = True

    if "name" not in latest.columns:
        latest["name"] = [f"CERT {int(c)}" for c in latest["cert"].tolist()]
    else:
        latest["name"] = [
            f"CERT {int(c)}" if pd.isna(n) or not str(n).strip() else str(n)
            for c, n in zip(latest["cert"].tolist(), latest["name"].tolist(), strict=True)
        ]

    if "stalp" not in latest.columns:
        latest["stalp"] = ""
    else:
        latest["stalp"] = ["" if pd.isna(s) else str(s) for s in latest["stalp"].tolist()]

    watch = latest.loc[latest["tier"] != "none"].copy().reset_index(drop=True)
    watch["flagged_by"] = [
        assign_flagged_by(int(r), bool(f))
        for r, f in zip(watch["score_rank"].tolist(), watch["run_risk_flag"].tolist(), strict=True)
    ]

    watch["_tier_order"] = watch["tier"].map({"review": 0, "monitor": 1})
    watch = (
        watch.sort_values(["_tier_order", "score_rank", "cert"], kind="mergesort")
        .drop(columns=["_tier_order"])
        .reset_index(drop=True)
    )

    preferred_cols = [
        "as_of_date",
        "cert",
        "name",
        "stalp",
        "asset",
        "peer_group",
        "tier",
        "flagged_by",
        "score",
        "score_rank",
        "prior_score_rank",
        "rank_change",
        "new_on_list",
        "run_risk_flag",
        "equity_to_assets_pct",
        "adjusted_equity_to_assets_pct",
        "uninsured_deposits_pct",
        "standout",
    ]
    ordered = [c for c in preferred_cols if c in watch.columns]
    return watch.loc[:, ordered]


def lookup_payload(scored_df: pd.DataFrame) -> dict[str, Any]:
    """Compact data for the one-bank search in the private report: every bank and the median of its size group."""
    import pandas as pd

    dates = pd.to_datetime(scored_df["as_of_date"])
    latest = scored_df.loc[dates == dates.max()].sort_values("score_rank").reset_index(drop=True)
    columns = {
        "equity": "equity_to_assets_pct",
        "after": "adjusted_equity_to_assets_pct",
        "capital": "rbc1aaj",
        "bad": "noncurrent_assets_to_assets_pct",
        "uninsured": "uninsured_deposits_pct",
    }
    nan = pd.Series(float("nan"), index=latest.index)
    figures = pd.DataFrame(
        {k: pd.to_numeric(latest[c], errors="coerce").astype(float) if c in latest else nan for k, c in columns.items()}
    )
    assets = _resolve_assets_thousands(latest)
    group = assets.map(lambda v: peer_size_group(None if pd.isna(v) else float(v)))
    medians = figures.groupby(group).median()
    flags = latest["run_risk_flag"] if "run_risk_flag" in latest else pd.Series(False, index=latest.index)

    def number(value: Any, digits: int = 2) -> float | None:
        return None if pd.isna(value) else round(float(value), digits)

    earlier = dates[dates < dates.max()]
    prior = scored_df.loc[dates == earlier.max()] if len(earlier) else scored_df.iloc[:0]
    chance_before = dict(zip(prior["cert"].astype(int), 100 * prior["score"].astype(float), strict=True))

    banks = [
        [
            int(latest.at[i, "cert"]),
            "" if pd.isna(latest.at[i, "name"]) else str(latest.at[i, "name"]),
            "" if pd.isna(latest.at[i, "stalp"]) else str(latest.at[i, "stalp"]),
            number(assets.at[i], 0),
            group.at[i],
            int(latest.at[i, "score_rank"]),
            round(100 * float(latest.at[i, "score"]), 4),
            bool(flags.fillna(False).at[i]),
            *(number(figures.at[i, k]) for k in columns),
            number(chance_before.get(int(latest.at[i, "cert"])), 4),
        ]
        for i in latest.index
    ]
    return {
        "columns": list(columns),
        "medians": {str(g): [number(medians.at[g, k]) for k in columns] for g in medians.index},
        "banks": banks,
    }


def lookup_table(scored_df: pd.DataFrame) -> pd.DataFrame:
    """Every bank scored in the latest quarter, so a reader can look up a bank that is not on the list."""
    import pandas as pd

    dates = pd.to_datetime(scored_df["as_of_date"])
    latest = scored_df.loc[dates == dates.max()].sort_values("score_rank")
    out = pd.DataFrame(
        {
            "rank": latest["score_rank"],
            "name": latest["name"],
            "state": latest["stalp"],
            "fdic_cert": latest["cert"],
            "chance_of_failing_within_12_months_pct": (100 * latest["score"].astype(float)).round(3),
        }
    )
    for source, target in (
        ("equity_to_assets_pct", "equity_to_assets_pct"),
        ("adjusted_equity_to_assets_pct", "equity_after_bond_losses_pct"),
        ("rbc1aaj", "regulatory_capital_pct"),
        ("uninsured_deposits_pct", "uninsured_deposits_pct"),
        ("noncurrent_assets_to_assets_pct", "bad_assets_to_assets_pct"),
    ):
        out[target] = latest[source].astype(float).round(2) if source in latest else None
    flag = latest["run_risk_flag"] if "run_risk_flag" in latest else pd.Series(False, index=latest.index)
    out["flagged_by_hidden_loss_check"] = flag.fillna(False).astype(bool)
    return out.reset_index(drop=True)
