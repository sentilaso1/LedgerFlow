"""Walk-forward quarterly failure scoring with strict label-window cutoff."""

from __future__ import annotations

from datetime import date, timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd

FEATURES: tuple[str, ...] = (
    "log10_asset",
    "asset_growth_1y_pct",
    "equity_to_assets_pct",
    "rbc1aaj",
    "rbcrwaj",
    "noncurrent_assets_to_assets_pct",
    "noncurrent_loans_to_loans_pct",
    "ntlnlsr",
    "ore_to_assets_pct",
    "p3asset_to_assets_pct",
    "roa",
    "roe",
    "nimy",
    "efficiency_ratio_pct",
    "roa_change_1y",
    "net_loans_to_deposits_pct",
    "coredep_to_assets_pct",
    "uninsured_deposits_pct",
    "securities_to_assets_pct",
    "cash_to_assets_pct",
)

FIRST_SCORE_YEAR = 2001
LABEL_HORIZON_DAYS = 365
NEGATIVE_SAMPLE_FRACTION = 0.25
NEGATIVE_SAMPLE_WEIGHT = 4.0
# The list changes a little with the random sample of healthy banks, so the score averages several samples.
ENSEMBLE_SEEDS: tuple[int, ...] = (0, 1, 2, 3, 4)
MEMBER_COLUMNS: tuple[str, ...] = tuple(f"score_m{seed}" for seed in ENSEMBLE_SEEDS)

REQUIRED_MODEL_COLUMNS: tuple[str, ...] = ("cert", "as_of_date", "failed_within_12m", *FEATURES)


def assert_no_label_leakage(train_as_of_dates: list[date], trained_before: date) -> None:
    """Assert every training row's 365-day label window closed strictly before `trained_before`."""
    horizon = timedelta(days=LABEL_HORIZON_DAYS)
    for as_of in train_as_of_dates:
        window_end = as_of + horizon
        if window_end >= trained_before:
            raise AssertionError(
                f"training row as_of_date={as_of} has label window ending {window_end} >= {trained_before}"
            )


def _build_classifier(seed: int):
    """Construct the configured HistGradientBoostingClassifier with lazy sklearn import."""
    from sklearn.ensemble import HistGradientBoostingClassifier

    return HistGradientBoostingClassifier(
        max_iter=150,
        learning_rate=0.08,
        max_leaf_nodes=15,
        min_samples_leaf=50,
        l2_regularization=1.0,
        early_stopping=False,
        random_state=seed,
    )


def score_walk_forward(frame: pd.DataFrame, *, first_year: int = FIRST_SCORE_YEAR) -> pd.DataFrame:
    """Train walk-forward by calendar year and return scored rows for `as_of_date` year >= `first_year`."""
    import numpy as np
    import pandas as pd

    missing = [col for col in REQUIRED_MODEL_COLUMNS if col not in frame.columns]
    if missing:
        raise ValueError(f"missing required model columns: {', '.join(missing)}")
    if frame.empty:
        raise ValueError("cannot score an empty frame")
    if frame["as_of_date"].isna().any() or frame["cert"].isna().any():
        raise ValueError("cert and as_of_date must not contain nulls")

    df = frame.copy()
    as_of_ts = pd.to_datetime(df["as_of_date"])
    df["as_of_date"] = as_of_ts.dt.date
    df["cert"] = pd.to_numeric(df["cert"], errors="raise").astype(np.int64)
    for col in FEATURES:
        df[col] = pd.to_numeric(df[col], errors="coerce").astype(np.float32)

    df = df.sort_values(["as_of_date", "cert"], kind="mergesort").reset_index(drop=True)

    sorted_ts = pd.to_datetime(df["as_of_date"])
    as_of_years = sorted_ts.dt.year.to_numpy()
    window_end_dates = (sorted_ts + pd.Timedelta(days=LABEL_HORIZON_DAYS)).dt.date.to_numpy()
    as_of_dates_arr = df["as_of_date"].to_numpy()

    max_year = int(as_of_years.max())
    if max_year < first_year:
        raise ValueError(f"no rows with as_of_date year >= {first_year}")

    y_bool = df["failed_within_12m"].fillna(False).astype(bool).to_numpy()
    y_int = y_bool.astype(np.int32)
    keep_samples = [
        y_bool | (np.random.default_rng(seed).random(len(df)) < NEGATIVE_SAMPLE_FRACTION)
        for seed in ENSEMBLE_SEEDS
    ]
    weights_all = np.where(y_bool, 1.0, NEGATIVE_SAMPLE_WEIGHT)
    x_all = df.loc[:, list(FEATURES)].to_numpy(dtype=np.float32, copy=True)

    members = np.full((len(df), len(ENSEMBLE_SEEDS)), np.nan, dtype=np.float64)
    trained_before_vals: list[date | None] = [None] * len(df)

    for year in range(first_year, max_year + 1):
        score_mask = as_of_years == year
        if not bool(score_mask.any()):
            continue

        cutoff = date(year, 1, 1)
        eligible_train = window_end_dates < cutoff
        if not bool(eligible_train.any()):
            raise ValueError(f"no training rows with label window closed before {cutoff}")

        score_idx = np.flatnonzero(score_mask)
        for member, (seed, keep_sample) in enumerate(zip(ENSEMBLE_SEEDS, keep_samples, strict=True)):
            train_mask = eligible_train & keep_sample
            # Guard tiny synthetic frames where the 25% draw happened to select zero negatives.
            if not bool((train_mask & ~y_bool).any()) and bool((eligible_train & ~y_bool).any()):
                train_mask = eligible_train
                train_weights = np.ones(int(train_mask.sum()), dtype=np.float64)
            else:
                train_weights = weights_all[train_mask]

            train_idx = np.flatnonzero(train_mask)
            assert_no_label_leakage(np.unique(as_of_dates_arr[train_idx]).tolist(), cutoff)

            y_train = y_int[train_idx]
            if np.unique(y_train).size < 2:
                raise ValueError(f"training rows before {cutoff} must contain both positive and negative labels")

            clf = _build_classifier(seed)
            clf.fit(x_all[train_idx], y_train, sample_weight=train_weights)
            members[score_idx, member] = clf.predict_proba(x_all[score_idx])[:, 1]
        for idx in score_idx.tolist():
            trained_before_vals[idx] = cutoff

    scored_mask = as_of_years >= first_year
    scored = df.loc[scored_mask].copy().reset_index(drop=True)
    scored["score"] = members[scored_mask].mean(axis=1)
    for member, column in enumerate(MEMBER_COLUMNS):
        scored[column] = members[scored_mask, member]
    scored["trained_before"] = [trained_before_vals[i] for i in np.flatnonzero(scored_mask).tolist()]

    ranked = scored.sort_values(
        ["as_of_date", "score", "cert"],
        ascending=[True, False, True],
        kind="mergesort",
    )
    ranked["score_rank"] = (ranked.groupby("as_of_date", sort=False).cumcount() + 1).astype(np.int32)
    return ranked.sort_values(["as_of_date", "cert"], kind="mergesort").reset_index(drop=True)
