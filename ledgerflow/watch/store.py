"""Snapshot-pinned PyIceberg input reader and `ds.bank_watch_scores` table writer."""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any

from ledgerflow.ops.store import OpsStore, PostgresOpsStore
from ledgerflow.watch.model import FEATURES, FIRST_SCORE_YEAR
from ledgerflow.watch.watchlist import assign_tiers

if TYPE_CHECKING:
    import pandas as pd
    import pyarrow as pa

CAPITAL_RATIOS = ("rbc1aaj", "rbcrwaj")

FEATURES_TABLE = "ds.bank_failure_features"
SOLVENCY_TABLE = "marts.fct_bank_solvency"
FAILURES_TABLE = "marts.fct_bank_failure"
WATCH_NAMESPACE = "ds"
WATCH_SCORES_TABLE = "ds.bank_watch_scores"

BANK_QUARTER_TABLE = "marts.fct_bank_quarter"
REQUIRED_PUBLICATIONS: tuple[str, ...] = (FEATURES_TABLE, SOLVENCY_TABLE, FAILURES_TABLE)

FEATURES_SELECTED_FIELDS: tuple[str, ...] = (
    "cert",
    "as_of_date",
    "feature_report_date",
    "stalp",
    "failed_within_12m",
    "label_faildate",
    "label_cutoff_date",
    "label_complete",
    *FEATURES,
)

SOLVENCY_SELECTED_FIELDS: tuple[str, ...] = (
    "cert",
    "repdte",
    "name",
    "asset",
    "adjusted_equity_to_assets_pct",
    "run_risk_flag",
    "run_risk_assessable",
)

FAILURES_SELECTED_FIELDS: tuple[str, ...] = (
    "cert",
    "name",
    "faildate",
    "restype",
)

WATCH_SCORES_COLUMNS: tuple[str, ...] = (
    "cert",
    "as_of_date",
    "report_date",
    "score",
    "score_rank",
    "banks_ranked",
    "tier",
    "run_risk_flag",
    "run_risk_assessable",
    "trained_before",
    "features_snapshot_id",
    "solvency_snapshot_id",
    "scored_at",
)

HORIZON_24M_DAYS = 730


@dataclass(frozen=True)
class WatchInputs:
    """Joined input frame and published snapshot metadata."""

    frame: pd.DataFrame
    features_snapshot_id: int
    solvency_snapshot_id: int
    failures_snapshot_id: int
    expected_scored_rows: int


@dataclass(frozen=True)
class WatchCheckResult:
    """Freshness status of `ds.bank_watch_scores` relative to `ops.current_publications`."""

    ok: bool
    published_snapshot_id: int | None
    table_snapshot_ids: tuple[int, ...]
    row_count: int
    detail: str


def _default_catalog() -> Any:
    from ledgerflow.ingest import load_settings
    from ledgerflow.ingest.bronze import connect

    return connect(load_settings())


def watch_scores_arrow_schema() -> pa.Schema:
    """Explicit PyArrow schema for `ds.bank_watch_scores`."""
    import pyarrow as pa

    return pa.schema(
        [
            pa.field("cert", pa.int32(), nullable=False),
            pa.field("as_of_date", pa.date32(), nullable=False),
            pa.field("report_date", pa.date32(), nullable=False),
            pa.field("score", pa.float64(), nullable=False),
            pa.field("score_rank", pa.int32(), nullable=False),
            pa.field("banks_ranked", pa.int32(), nullable=False),
            pa.field("tier", pa.string(), nullable=False),
            pa.field("run_risk_flag", pa.bool_(), nullable=False),
            pa.field("run_risk_assessable", pa.bool_(), nullable=False),
            pa.field("trained_before", pa.date32(), nullable=False),
            pa.field("features_snapshot_id", pa.int64(), nullable=False),
            pa.field("solvency_snapshot_id", pa.int64(), nullable=False),
            pa.field("scored_at", pa.timestamp("us", tz="UTC"), nullable=False),
        ]
    )


def resolve_published_snapshots(ops_store: OpsStore | None = None) -> dict[str, int]:
    """Return published snapshot IDs for required watch input tables; raise if any is unpublished."""
    store = ops_store if ops_store is not None else PostgresOpsStore.from_env()
    advice = "load, check and publish the bank data first: python -m ledgerflow.quickstart"
    try:
        pubs = store.get_current_publications()
    except Exception as exc:
        if getattr(exc, "sqlstate", None) == "42P01":  # undefined table: no pipeline has ever run here
            raise RuntimeError(f"nothing has been published yet; {advice}") from exc
        raise
    missing = [name for name in REQUIRED_PUBLICATIONS if name not in pubs]
    if missing:
        raise RuntimeError(f"unpublished required table(s): {', '.join(missing)}; {advice}")
    return {name: int(pubs[name].snapshot_id) for name in REQUIRED_PUBLICATIONS}


def join_features_and_solvency(
    features_df: pd.DataFrame,
    solvency_df: pd.DataFrame,
    failures_df: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """Left-join features to solvency on `(cert, feature_report_date = repdte)` with 1:1 validation."""
    import numpy as np
    import pandas as pd

    feat = features_df.copy()
    solv = solvency_df.copy()

    feat["cert"] = pd.to_numeric(feat["cert"], errors="raise").astype(np.int64)
    feat["as_of_date"] = pd.to_datetime(feat["as_of_date"]).dt.date
    feat["feature_report_date"] = pd.to_datetime(feat["feature_report_date"]).dt.date
    for col in FEATURES:
        if col in feat.columns:
            feat[col] = pd.to_numeric(feat[col], errors="coerce").astype(np.float32)
    # The FDIC writes 0 for a capital ratio the bank did not report; a bank with equity has no ratio of zero.
    # Tested before it was adopted: docs/experiments/2027-01-01-unreported-capital-ratios.md
    for col in CAPITAL_RATIOS:
        if col in feat.columns and "equity_to_assets_pct" in feat.columns:
            feat.loc[(feat[col] == 0) & (feat["equity_to_assets_pct"] > 0), col] = np.nan

    if not solv.empty:
        solv["cert"] = pd.to_numeric(solv["cert"], errors="raise").astype(np.int64)
        solv["repdte"] = pd.to_datetime(solv["repdte"]).dt.date
    else:
        solv["cert"] = pd.Series(dtype=np.int64)
        solv["repdte"] = pd.Series(dtype="object")

    solv_cols = [c for c in SOLVENCY_SELECTED_FIELDS if c in solv.columns]
    merged = feat.merge(
        solv.loc[:, solv_cols],
        left_on=["cert", "feature_report_date"],
        right_on=["cert", "repdte"],
        how="left",
        validate="one_to_one",
    )
    if "repdte" in merged.columns:
        merged = merged.drop(columns=["repdte"])

    merged["run_risk_flag"] = merged["run_risk_flag"].fillna(False).astype(bool)
    merged["run_risk_assessable"] = merged["run_risk_assessable"].fillna(False).astype(bool)
    if "adjusted_equity_to_assets_pct" in merged.columns:
        merged["adjusted_equity_to_assets_pct"] = pd.to_numeric(
            merged["adjusted_equity_to_assets_pct"], errors="coerce"
        ).astype(np.float64)
    if "asset" in merged.columns:
        merged["asset"] = pd.to_numeric(merged["asset"], errors="coerce").astype(np.float64)

    if failures_df is not None and not failures_df.empty:
        merged = _attach_failures_context(merged, failures_df)
    return merged


def _attach_failures_context(merged: pd.DataFrame, failures_df: pd.DataFrame) -> pd.DataFrame:
    """Attach `failed_within_24m` and backfill missing failed-bank names from `fct_bank_failure`."""
    import pandas as pd

    fail = failures_df.copy()
    is_failure = fail["restype"].astype(str) == "FAILURE"
    valid = fail.loc[is_failure & fail["cert"].notna() & fail["faildate"].notna()].copy()
    if valid.empty:
        merged["failed_within_24m"] = merged["failed_within_12m"].fillna(False).astype(bool)
        return merged

    valid["cert"] = pd.to_numeric(valid["cert"], errors="raise").astype(int)
    valid["faildate"] = pd.to_datetime(valid["faildate"]).dt.date

    faildates_by_cert: dict[int, list[date]] = {}
    name_by_cert: dict[int, str] = {}
    for cert, fdate, fname in zip(
        valid["cert"].tolist(),
        valid["faildate"].tolist(),
        valid["name"].tolist() if "name" in valid.columns else [None] * len(valid),
        strict=True,
    ):
        faildates_by_cert.setdefault(int(cert), []).append(fdate)
        if fname is not None and not pd.isna(fname) and str(fname).strip():
            name_by_cert.setdefault(int(cert), str(fname))

    horizon = timedelta(days=HORIZON_24M_DAYS)
    f24: list[bool] = []
    for cert, as_of in zip(merged["cert"].tolist(), merged["as_of_date"].tolist(), strict=True):
        fdates = faildates_by_cert.get(int(cert))
        f24.append(bool(fdates and any(as_of < d <= as_of + horizon for d in fdates)))
    merged["failed_within_24m"] = f24

    if "name" in merged.columns and name_by_cert:
        filled_names: list[Any] = []
        for cert, cur in zip(merged["cert"].tolist(), merged["name"].tolist(), strict=True):
            if pd.isna(cur) or not str(cur).strip():
                filled_names.append(name_by_cert.get(int(cert), cur))
            else:
                filled_names.append(cur)
        merged["name"] = filled_names
    return merged


def load_published_inputs(
    *,
    ops_store: OpsStore | None = None,
    catalog: Any | None = None,
) -> WatchInputs:
    """Scan published Iceberg snapshots of features, solvency, and failures and join them."""
    import pandas as pd

    snapshots = resolve_published_snapshots(ops_store)
    cat = catalog if catalog is not None else _default_catalog()

    feat_arrow = (
        cat.load_table(FEATURES_TABLE)
        .scan(snapshot_id=snapshots[FEATURES_TABLE], selected_fields=FEATURES_SELECTED_FIELDS)
        .to_arrow()
    )
    solv_arrow = (
        cat.load_table(SOLVENCY_TABLE)
        .scan(snapshot_id=snapshots[SOLVENCY_TABLE], selected_fields=SOLVENCY_SELECTED_FIELDS)
        .to_arrow()
    )
    fail_arrow = (
        cat.load_table(FAILURES_TABLE)
        .scan(snapshot_id=snapshots[FAILURES_TABLE], selected_fields=FAILURES_SELECTED_FIELDS)
        .to_arrow()
    )

    feat_df = feat_arrow.to_pandas()
    solv_df = solv_arrow.to_pandas()
    fail_df = fail_arrow.to_pandas()

    expected_rows = int((pd.to_datetime(feat_df["as_of_date"]).dt.year >= FIRST_SCORE_YEAR).sum())
    joined = join_features_and_solvency(feat_df, solv_df, fail_df)
    return WatchInputs(
        frame=joined,
        features_snapshot_id=snapshots[FEATURES_TABLE],
        solvency_snapshot_id=snapshots[SOLVENCY_TABLE],
        failures_snapshot_id=snapshots[FAILURES_TABLE],
        expected_scored_rows=expected_rows,
    )


def load_stored_scores(catalog: Any | None = None) -> pd.DataFrame:
    """Scores and ranks as the last `run` wrote them, to replay the past without training again."""
    cat = catalog if catalog is not None else _default_catalog()
    fields = ("cert", "as_of_date", "score", "score_rank", "features_snapshot_id")
    return cat.load_table(WATCH_SCORES_TABLE).scan(selected_fields=fields).to_arrow().to_pandas()


def load_published_failures(
    *, ops_store: OpsStore | None = None, catalog: Any | None = None
) -> tuple[pd.DataFrame, date]:
    """Published failure records and the day through which they are complete (start of the run that loaded them)."""
    ops = ops_store if ops_store is not None else PostgresOpsStore.from_env()
    snapshot_id = resolve_published_snapshots(ops)[FAILURES_TABLE]
    publication = ops.get_current_publications()[FAILURES_TABLE]
    run = ops.get_run(publication.run_id)
    if run is None:
        raise RuntimeError(f"run {publication.run_id} that published {FAILURES_TABLE} is not in the run log")
    cat = catalog if catalog is not None else _default_catalog()
    frame = (
        cat.load_table(FAILURES_TABLE)
        .scan(snapshot_id=snapshot_id, selected_fields=FAILURES_SELECTED_FIELDS)
        .to_arrow()
        .to_pandas()
    )
    return frame, run.started_at.date()


def load_scenario_frame(
    report_date: date, *, ops_store: OpsStore | None = None, catalog: Any | None = None
) -> pd.DataFrame | None:
    """Cash, bonds, equity and uninsured deposits per bank at `report_date`; None when cash is not published."""
    import pandas as pd
    from pyiceberg.expressions import EqualTo

    ops = ops_store if ops_store is not None else PostgresOpsStore.from_env()
    pubs = ops.get_current_publications()
    if BANK_QUARTER_TABLE not in pubs:
        return None
    cat = catalog if catalog is not None else _default_catalog()
    at_date = EqualTo("repdte", report_date.isoformat())

    def read(table: str, fields: tuple[str, ...]) -> pd.DataFrame:
        scan = cat.load_table(table).scan(
            snapshot_id=int(pubs[table].snapshot_id), selected_fields=fields, row_filter=at_date
        )
        return scan.to_arrow().to_pandas()

    bonds = read(SOLVENCY_TABLE, ("cert", "scaf", "schf", "htm_unrealized_loss", "eqtot", "asset", "depuninsured"))
    cash = read(BANK_QUARTER_TABLE, ("cert", "chbal"))
    merged = bonds.merge(cash, on="cert", how="left", validate="one_to_one")
    return merged.apply(pd.to_numeric, errors="coerce")


def build_watch_scores_frame(
    scored_df: pd.DataFrame,
    *,
    features_snapshot_id: int,
    solvency_snapshot_id: int,
    scored_at: datetime,
) -> pd.DataFrame:
    """Project the scored frame onto the `ds.bank_watch_scores` column layout."""
    import numpy as np
    import pandas as pd

    if scored_at.tzinfo is None:
        scored_ts = scored_at.replace(tzinfo=timezone.utc)
    else:
        scored_ts = scored_at.astimezone(timezone.utc)

    df = scored_df.copy()
    report_col = "report_date" if "report_date" in df.columns else "feature_report_date"
    if report_col not in df.columns:
        raise ValueError("scored frame must contain 'report_date' or 'feature_report_date'")

    out = pd.DataFrame(index=df.index)
    out["cert"] = pd.to_numeric(df["cert"], errors="raise").astype(np.int32)
    out["as_of_date"] = pd.to_datetime(df["as_of_date"]).dt.date
    out["report_date"] = pd.to_datetime(df[report_col]).dt.date
    out["score"] = pd.to_numeric(df["score"], errors="raise").astype(np.float64)
    out["score_rank"] = pd.to_numeric(df["score_rank"], errors="raise").astype(np.int32)

    if "banks_ranked" in df.columns:
        out["banks_ranked"] = pd.to_numeric(df["banks_ranked"], errors="raise").astype(np.int32)
    else:
        counts = out.groupby("as_of_date", sort=False)["cert"].transform("count")
        out["banks_ranked"] = counts.astype(np.int32)

    run_risk_flag = (
        df["run_risk_flag"].fillna(False).astype(bool)
        if "run_risk_flag" in df.columns
        else pd.Series(False, index=df.index, dtype=bool)
    )
    run_risk_assessable = (
        df["run_risk_assessable"].fillna(False).astype(bool)
        if "run_risk_assessable" in df.columns
        else pd.Series(False, index=df.index, dtype=bool)
    )

    if "tier" in df.columns:
        out["tier"] = df["tier"].astype(str)
    else:
        out["tier"] = assign_tiers(out["score_rank"], run_risk_flag)

    out["run_risk_flag"] = run_risk_flag
    out["run_risk_assessable"] = run_risk_assessable
    out["trained_before"] = pd.to_datetime(df["trained_before"]).dt.date
    out["features_snapshot_id"] = np.int64(features_snapshot_id)
    out["solvency_snapshot_id"] = np.int64(solvency_snapshot_id)
    out["scored_at"] = scored_ts
    return out.loc[:, list(WATCH_SCORES_COLUMNS)]


def validate_watch_scores(scores_df: pd.DataFrame, *, expected_rows: int) -> None:
    """Validate uniqueness, complete 1..n ranks per date, score bounds [0, 1], and row count."""
    import numpy as np
    import pandas as pd

    missing = [col for col in WATCH_SCORES_COLUMNS if col not in scores_df.columns]
    if missing:
        raise ValueError(f"watch scores missing required column(s): {', '.join(missing)}")

    if len(scores_df) != int(expected_rows):
        raise ValueError(
            f"watch scores row count {len(scores_df)} != features rows with as_of year >= 2001 "
            f"({expected_rows})"
        )

    for col in WATCH_SCORES_COLUMNS:
        if scores_df[col].isna().any():
            raise ValueError(f"watch scores column {col!r} contains null values")

    if scores_df.duplicated(subset=["cert", "as_of_date"]).any():
        raise ValueError("duplicate (cert, as_of_date) keys in watch scores")

    scores = pd.to_numeric(scores_df["score"], errors="coerce").to_numpy(dtype=np.float64)
    if np.isnan(scores).any() or bool((scores < 0.0).any()) or bool((scores > 1.0).any()):
        raise ValueError("all scores must be finite numbers within [0, 1]")

    valid_tiers = {"review", "monitor", "none"}
    bad_tiers = set(scores_df["tier"].unique().tolist()) - valid_tiers
    if bad_tiers:
        raise ValueError(f"invalid tier value(s): {sorted(bad_tiers)}")

    for as_of, grp in scores_df.groupby("as_of_date", sort=False):
        n = len(grp)
        ranks = pd.to_numeric(grp["score_rank"], errors="raise").to_numpy(dtype=np.int64)
        banks_ranked = pd.to_numeric(grp["banks_ranked"], errors="raise").to_numpy(dtype=np.int64)
        if int(ranks.min()) != 1 or int(ranks.max()) != n or np.unique(ranks).size != n:
            raise ValueError(f"ranks on {as_of} are not a complete 1..{n} sequence")
        if not bool((banks_ranked == n).all()):
            raise ValueError(f"banks_ranked on {as_of} does not equal {n}")


def scores_frame_to_arrow(scores_df: pd.DataFrame) -> pa.Table:
    """Convert a validated watch scores DataFrame to an explicit-schema PyArrow Table."""
    import pyarrow as pa

    schema = watch_scores_arrow_schema()
    scored_at_vals = [
        ts.to_pydatetime() if hasattr(ts, "to_pydatetime") else ts for ts in scores_df["scored_at"].tolist()
    ]
    arrays = [
        pa.array(scores_df["cert"].tolist(), type=pa.int32()),
        pa.array(scores_df["as_of_date"].tolist(), type=pa.date32()),
        pa.array(scores_df["report_date"].tolist(), type=pa.date32()),
        pa.array(scores_df["score"].tolist(), type=pa.float64()),
        pa.array(scores_df["score_rank"].tolist(), type=pa.int32()),
        pa.array(scores_df["banks_ranked"].tolist(), type=pa.int32()),
        pa.array(scores_df["tier"].tolist(), type=pa.string()),
        pa.array(scores_df["run_risk_flag"].tolist(), type=pa.bool_()),
        pa.array(scores_df["run_risk_assessable"].tolist(), type=pa.bool_()),
        pa.array(scores_df["trained_before"].tolist(), type=pa.date32()),
        pa.array(scores_df["features_snapshot_id"].tolist(), type=pa.int64()),
        pa.array(scores_df["solvency_snapshot_id"].tolist(), type=pa.int64()),
        pa.array(scored_at_vals, type=pa.timestamp("us", tz="UTC")),
    ]
    return pa.Table.from_arrays(arrays, schema=schema)


def write_watch_scores(
    scores_df: pd.DataFrame,
    *,
    expected_rows: int,
    catalog: Any | None = None,
) -> int:
    """Validate, atomically overwrite `ds.bank_watch_scores` in one commit, and read back row count."""
    validate_watch_scores(scores_df, expected_rows=expected_rows)
    arrow_table = scores_frame_to_arrow(scores_df)
    cat = catalog if catalog is not None else _default_catalog()

    try:
        from pyiceberg.exceptions import NamespaceAlreadyExistsError, NoSuchTableError
    except ModuleNotFoundError:
        NamespaceAlreadyExistsError = FileExistsError  # type: ignore[misc,assignment]
        NoSuchTableError = KeyError  # type: ignore[misc,assignment]

    try:
        cat.create_namespace(WATCH_NAMESPACE)
    except (NamespaceAlreadyExistsError, FileExistsError):
        pass

    try:
        table = cat.load_table(WATCH_SCORES_TABLE)
    except (NoSuchTableError, KeyError):
        table = cat.create_table(WATCH_SCORES_TABLE, schema=arrow_table.schema)

    with warnings.catch_warnings():
        warnings.filterwarnings("ignore", message="Delete operation did not match any records")
        table.overwrite(arrow_table)

    read_back = cat.load_table(WATCH_SCORES_TABLE).scan(selected_fields=("cert",)).to_arrow().num_rows
    if int(read_back) != int(arrow_table.num_rows):
        raise RuntimeError(
            f"{WATCH_SCORES_TABLE} read-back count {read_back} != written count {arrow_table.num_rows}"
        )
    return int(read_back)


def check_watch_scores(
    *,
    ops_store: OpsStore | None = None,
    catalog: Any | None = None,
) -> WatchCheckResult:
    """Verify `ds.bank_watch_scores` exists and matches the published `ds.bank_failure_features`."""
    store = ops_store if ops_store is not None else PostgresOpsStore.from_env()
    pubs = store.get_current_publications()
    if FEATURES_TABLE not in pubs:
        return WatchCheckResult(
            ok=False,
            published_snapshot_id=None,
            table_snapshot_ids=(),
            row_count=0,
            detail=f"{FEATURES_TABLE} is not published",
        )
    published_id = int(pubs[FEATURES_TABLE].snapshot_id)
    cat = catalog if catalog is not None else _default_catalog()

    try:
        from pyiceberg.exceptions import NoSuchTableError
    except ModuleNotFoundError:
        NoSuchTableError = KeyError  # type: ignore[misc,assignment]

    try:
        table = cat.load_table(WATCH_SCORES_TABLE)
    except (NoSuchTableError, KeyError):
        return WatchCheckResult(
            ok=False,
            published_snapshot_id=published_id,
            table_snapshot_ids=(),
            row_count=0,
            detail=f"{WATCH_SCORES_TABLE} does not exist",
        )

    arrow_col = table.scan(selected_fields=("features_snapshot_id",)).to_arrow()
    row_count = int(arrow_col.num_rows)
    if row_count == 0:
        return WatchCheckResult(
            ok=False,
            published_snapshot_id=published_id,
            table_snapshot_ids=(),
            row_count=0,
            detail=f"{WATCH_SCORES_TABLE} is empty",
        )

    raw_vals = arrow_col["features_snapshot_id"].to_pylist()
    has_null = any(v is None for v in raw_vals)
    distinct_ids = tuple(sorted({int(v) for v in raw_vals if v is not None}))
    if has_null or distinct_ids != (published_id,):
        return WatchCheckResult(
            ok=False,
            published_snapshot_id=published_id,
            table_snapshot_ids=distinct_ids,
            row_count=row_count,
            detail=(
                f"stale features_snapshot_id in {WATCH_SCORES_TABLE}: "
                f"table has {list(distinct_ids)}, published is {published_id}"
            ),
        )
    return WatchCheckResult(
        ok=True,
        published_snapshot_id=published_id,
        table_snapshot_ids=distinct_ids,
        row_count=row_count,
        detail=f"matches published {FEATURES_TABLE} snapshot {published_id}",
    )
