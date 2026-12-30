"""Pure backtest functions over `label_complete` rows of the scored bank-quarter frame."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pandas as pd

DEFAULT_TOP_NS: tuple[int, ...] = (10, 25, 50, 100, 200)
SCORE_BAND_EDGES: tuple[float, ...] = (0.0, 0.0005, 0.002, 0.01, 0.05, 0.2, 0.5, 1.0)
CASE_STUDY_CERTS: tuple[int, ...] = (24735, 57053, 59017, 27332)
ERA_BOUNDS: tuple[tuple[int, int | None], ...] = ((2001, 2006), (2007, 2013), (2014, None))
THIN_EQUITY_PCT = 2.0
WELL_CAPITALIZED_PCT = 5.0  # US leverage ratio line for a well capitalized bank
HORIZON_24M_DAYS = 730
EQUITY_FLOOR_PCT = 0.01


@dataclass(frozen=True)
class EraTopNRow:
    """Catch rate, review workload, lead time, and simple-rule benchmarks for one `(era, N)`."""

    era: str
    start_year: int
    end_year: int | None
    n: int
    quarters: int
    failed_banks: int
    caught: int
    caught_pct: float | None
    distinct_banks_flagged: int
    reviews: int
    median_lead_days: float | None
    low_equity_caught: int
    low_equity_caught_pct: float | None
    high_noncurrent_to_equity_caught: int
    high_noncurrent_to_equity_caught_pct: float | None
    extra_reviews_per_extra_bank: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "era": self.era,
            "start_year": self.start_year,
            "end_year": self.end_year,
            "n": self.n,
            "quarters": self.quarters,
            "failed_banks": self.failed_banks,
            "caught": self.caught,
            "caught_pct": self.caught_pct,
            "distinct_banks_flagged": self.distinct_banks_flagged,
            "reviews": self.reviews,
            "median_lead_days": self.median_lead_days,
            "low_equity_caught": self.low_equity_caught,
            "low_equity_caught_pct": self.low_equity_caught_pct,
            "high_noncurrent_to_equity_caught": self.high_noncurrent_to_equity_caught,
            "high_noncurrent_to_equity_caught_pct": self.high_noncurrent_to_equity_caught_pct,
            "extra_reviews_per_extra_bank": self.extra_reviews_per_extra_bank,
        }


@dataclass(frozen=True)
class ScoreBandRow:
    """Observed 12-month failure frequency within one predicted probability band."""

    low: float
    high: float
    include_high: bool
    n: int
    failures: int
    mean_score: float | None
    observed_rate: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "low": self.low,
            "high": self.high,
            "include_high": self.include_high,
            "n": self.n,
            "failures": self.failures,
            "mean_score": self.mean_score,
            "observed_rate": self.observed_rate,
        }


@dataclass(frozen=True)
class YearlyExpectedActualRow:
    """Expected (`sum(score)`) versus actual failing banks on each year's last `as_of_date`."""

    year: int
    as_of_date: date
    banks: int
    expected_failures: float
    actual_failures: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "year": self.year,
            "as_of_date": self.as_of_date.isoformat(),
            "banks": self.banks,
            "expected_failures": self.expected_failures,
            "actual_failures": self.actual_failures,
        }


@dataclass(frozen=True)
class RunRiskYearRow:
    """Annual summary of the solvency/uninsured-deposit run-risk flag."""

    year: int
    assessable: int
    flagged: int
    failed_within_12m: int
    failed_within_24m: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "year": self.year,
            "assessable": self.assessable,
            "flagged": self.flagged,
            "failed_within_12m": self.failed_within_12m,
            "failed_within_24m": self.failed_within_24m,
        }


@dataclass(frozen=True)
class CaseStudyRow:
    """Last pre-failure snapshot and earliest run-risk trigger for a failed bank case study."""

    cert: int
    name: str
    as_of_date: date
    label_faildate: date
    score_rank: int
    banks_scored: int
    equity_to_assets_pct: float | None
    adjusted_equity_to_assets_pct: float | None
    uninsured_deposits_pct: float | None
    run_risk_flag: bool
    lead_days: int
    first_run_risk_date: date | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "cert": self.cert,
            "name": self.name,
            "as_of_date": self.as_of_date.isoformat(),
            "label_faildate": self.label_faildate.isoformat(),
            "score_rank": self.score_rank,
            "banks_scored": self.banks_scored,
            "equity_to_assets_pct": self.equity_to_assets_pct,
            "adjusted_equity_to_assets_pct": self.adjusted_equity_to_assets_pct,
            "uninsured_deposits_pct": self.uninsured_deposits_pct,
            "run_risk_flag": self.run_risk_flag,
            "lead_days": self.lead_days,
            "first_run_risk_date": (
                self.first_run_risk_date.isoformat() if self.first_run_risk_date is not None else None
            ),
        }


@dataclass(frozen=True)
class MissedBankRow:
    """A failed bank since 2014 caught neither by model top 25 nor by `run_risk_flag`."""

    cert: int
    name: str
    stalp: str
    as_of_date: date
    label_faildate: date
    score_rank: int
    best_score_rank: int
    equity_to_assets_pct: float | None
    noncurrent_assets_to_assets_pct: float | None
    roa: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "cert": self.cert,
            "name": self.name,
            "stalp": self.stalp,
            "as_of_date": self.as_of_date.isoformat(),
            "label_faildate": self.label_faildate.isoformat(),
            "score_rank": self.score_rank,
            "best_score_rank": self.best_score_rank,
            "equity_to_assets_pct": self.equity_to_assets_pct,
            "noncurrent_assets_to_assets_pct": self.noncurrent_assets_to_assets_pct,
            "roa": self.roa,
        }


@dataclass(frozen=True)
class ThinEquityRow:
    """Distinct banks of one group since 2014 at one level of regulatory capital, and how many failed."""

    label: str
    banks: int
    failed: int

    def to_dict(self) -> dict[str, Any]:
        return {"label": self.label, "banks": self.banks, "failed": self.failed}


@dataclass(frozen=True)
class BacktestResult:
    """Complete honest walk-forward backtest results over `label_complete` rows."""

    label_cutoff_date: date | None
    complete_quarters: int
    complete_rows: int
    headline_caught_since_2014: int
    headline_failed_since_2014: int
    headline_member_range: tuple[int, int] | None
    era_top_n: tuple[EraTopNRow, ...]
    score_bands: tuple[ScoreBandRow, ...]
    yearly_expected_actual: tuple[YearlyExpectedActualRow, ...]
    run_risk_by_year: tuple[RunRiskYearRow, ...]
    case_studies: tuple[CaseStudyRow, ...]
    missed_since_2014: tuple[MissedBankRow, ...]
    thin_equity_since_2014: tuple[ThinEquityRow, ...] = ()
    hidden_loss_since_2014: tuple[ThinEquityRow, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "label_cutoff_date": (
                self.label_cutoff_date.isoformat() if self.label_cutoff_date is not None else None
            ),
            "complete_quarters": self.complete_quarters,
            "complete_rows": self.complete_rows,
            "headline_caught_since_2014": self.headline_caught_since_2014,
            "headline_failed_since_2014": self.headline_failed_since_2014,
            "headline_member_range": (
                list(self.headline_member_range) if self.headline_member_range is not None else None
            ),
            "era_top_n": [row.to_dict() for row in self.era_top_n],
            "score_bands": [row.to_dict() for row in self.score_bands],
            "yearly_expected_actual": [row.to_dict() for row in self.yearly_expected_actual],
            "run_risk_by_year": [row.to_dict() for row in self.run_risk_by_year],
            "case_studies": [row.to_dict() for row in self.case_studies],
            "missed_since_2014": [row.to_dict() for row in self.missed_since_2014],
            "thin_equity_since_2014": [row.to_dict() for row in self.thin_equity_since_2014],
            "hidden_loss_since_2014": [row.to_dict() for row in self.hidden_loss_since_2014],
        }


def _opt_float(val: Any) -> float | None:
    import pandas as pd

    return None if pd.isna(val) else float(val)


def _complete_only(scored_df: pd.DataFrame) -> pd.DataFrame:
    """Filter to `label_complete` rows and normalize core date, boolean, and key types."""
    import numpy as np
    import pandas as pd

    if "label_complete" not in scored_df.columns:
        raise ValueError("scored frame must contain 'label_complete'")
    mask = scored_df["label_complete"].fillna(False).astype(bool)
    df = scored_df.loc[mask].copy().reset_index(drop=True)
    if df.empty:
        return df

    df["cert"] = pd.to_numeric(df["cert"], errors="raise").astype(np.int64)
    df["as_of_date"] = pd.to_datetime(df["as_of_date"]).dt.date
    df["score"] = pd.to_numeric(df["score"], errors="raise").astype(np.float64)
    df["score_rank"] = pd.to_numeric(df["score_rank"], errors="raise").astype(np.int32)
    df["failed_within_12m"] = df["failed_within_12m"].fillna(False).astype(bool)

    if "label_faildate" in df.columns:
        fail_ts = pd.to_datetime(df["label_faildate"], errors="coerce")
        df["label_faildate"] = [None if pd.isna(ts) else ts.date() for ts in fail_ts]
    else:
        df["label_faildate"] = None

    if "label_cutoff_date" in df.columns:
        cut_ts = pd.to_datetime(df["label_cutoff_date"], errors="coerce")
        df["label_cutoff_date"] = [None if pd.isna(ts) else ts.date() for ts in cut_ts]

    for bcol in ("run_risk_flag", "run_risk_assessable"):
        if bcol in df.columns:
            df[bcol] = df[bcol].fillna(False).astype(bool)
        else:
            df[bcol] = False

    if "failed_within_24m" in df.columns:
        df["failed_within_24m"] = df["failed_within_24m"].fillna(False).astype(bool)
    else:
        df["failed_within_24m"] = _infer_failed_within_24m(df)

    return df


def _infer_failed_within_24m(df: pd.DataFrame) -> list[bool]:
    """Derive `failed_within_24m` from observed `label_faildate` values when not pre-attached."""
    faildates_by_cert: dict[int, set[date]] = {}
    for cert, fdate in zip(df["cert"].tolist(), df["label_faildate"].tolist(), strict=True):
        if fdate is not None:
            faildates_by_cert.setdefault(int(cert), set()).add(fdate)

    horizon = timedelta(days=HORIZON_24M_DAYS)
    out: list[bool] = []
    for cert, as_of, f12 in zip(
        df["cert"].tolist(),
        df["as_of_date"].tolist(),
        df["failed_within_12m"].tolist(),
        strict=True,
    ):
        if f12:
            out.append(True)
            continue
        fdates = faildates_by_cert.get(int(cert))
        out.append(bool(fdates and any(as_of < d <= as_of + horizon for d in fdates)))
    return out


def add_simple_rule_ranks(scored_df: pd.DataFrame) -> pd.DataFrame:
    """Attach per-quarter `low_equity_rank` and `high_noncurrent_to_equity_rank` (ties broken by cert)."""
    import numpy as np
    import pandas as pd

    df = scored_df.copy()
    if df.empty:
        df["low_equity_rank"] = pd.Series(dtype=np.int32)
        df["high_noncurrent_to_equity_rank"] = pd.Series(dtype=np.int32)
        return df

    eq = (
        pd.to_numeric(df["equity_to_assets_pct"], errors="coerce").astype(np.float64)
        if "equity_to_assets_pct" in df.columns
        else pd.Series(np.nan, index=df.index, dtype=np.float64)
    )
    nca = (
        pd.to_numeric(df["noncurrent_assets_to_assets_pct"], errors="coerce").astype(np.float64)
        if "noncurrent_assets_to_assets_pct" in df.columns
        else pd.Series(np.nan, index=df.index, dtype=np.float64)
    )

    eq_clamped = np.where(eq.notna() & (eq <= 0.0), EQUITY_FLOOR_PCT, eq)
    ratio = nca / eq_clamped

    df["_eq_na"] = eq.isna()
    df["_eq_val"] = eq
    eq_sorted = df.sort_values(
        ["as_of_date", "_eq_na", "_eq_val", "cert"],
        ascending=[True, True, True, True],
        kind="mergesort",
    )
    df.loc[eq_sorted.index, "low_equity_rank"] = (
        eq_sorted.groupby("as_of_date", sort=False).cumcount() + 1
    ).to_numpy(dtype=np.int32)

    df["_ratio_na"] = pd.isna(ratio)
    df["_ratio_val"] = ratio
    ratio_sorted = df.sort_values(
        ["as_of_date", "_ratio_na", "_ratio_val", "cert"],
        ascending=[True, True, False, True],
        kind="mergesort",
    )
    df.loc[ratio_sorted.index, "high_noncurrent_to_equity_rank"] = (
        ratio_sorted.groupby("as_of_date", sort=False).cumcount() + 1
    ).to_numpy(dtype=np.int32)

    df["low_equity_rank"] = df["low_equity_rank"].astype(np.int32)
    df["high_noncurrent_to_equity_rank"] = df["high_noncurrent_to_equity_rank"].astype(np.int32)
    return df.drop(columns=["_eq_na", "_eq_val", "_ratio_na", "_ratio_val"])


def compute_era_top_n(
    scored_df: pd.DataFrame,
    top_ns: Sequence[int] = DEFAULT_TOP_NS,
) -> tuple[EraTopNRow, ...]:
    """Evaluate top-N catch rates, review counts, lead days, and simple rules across eras."""
    import numpy as np
    import pandas as pd

    df = add_simple_rule_ranks(_complete_only(scored_df))
    sorted_ns = tuple(sorted(int(n) for n in top_ns))
    if df.empty:
        return ()

    years = pd.to_datetime(df["as_of_date"]).dt.year.to_numpy()
    max_year = int(years.max())
    rows: list[EraTopNRow] = []

    for start_year, end_year in ERA_BOUNDS:
        if end_year is None:
            era_mask = years >= start_year
            resolved_end = max_year if max_year >= start_year else None
            suffix = str(resolved_end) if resolved_end is not None else "latest"
            era_label = f"{start_year}-{suffix}"
        else:
            era_mask = (years >= start_year) & (years <= end_year)
            resolved_end = end_year
            era_label = f"{start_year}-{end_year}"

        era_df = df.loc[era_mask]
        if era_df.empty:
            continue

        quarters = int(era_df["as_of_date"].nunique())
        fail_df = era_df.loc[era_df["failed_within_12m"]]
        failed_banks = int(fail_df["cert"].nunique())

        prev_reviews: int | None = None
        prev_caught: int | None = None

        for n in sorted_ns:
            flagged = era_df.loc[era_df["score_rank"] <= n]
            reviews = int(len(flagged))
            distinct_flagged = int(flagged["cert"].nunique())

            caught_df = fail_df.loc[fail_df["score_rank"] <= n]
            caught = int(caught_df["cert"].nunique())
            caught_pct = (100.0 * caught / failed_banks) if failed_banks > 0 else None

            if caught > 0:
                valid_lead = caught_df.loc[caught_df["label_faildate"].notna()]
                if not valid_lead.empty:
                    leads = [
                        (fdate - as_of).days
                        for as_of, fdate in zip(
                            valid_lead["as_of_date"].tolist(),
                            valid_lead["label_faildate"].tolist(),
                            strict=True,
                        )
                    ]
                    lead_frame = pd.DataFrame({"cert": valid_lead["cert"].to_numpy(), "lead": leads})
                    max_per_bank = lead_frame.groupby("cert", sort=False)["lead"].max().to_numpy()
                    median_lead: float | None = float(np.median(max_per_bank))
                else:
                    median_lead = None
            else:
                median_lead = None

            eq_caught = int(fail_df.loc[fail_df["low_equity_rank"] <= n, "cert"].nunique())
            eq_pct = (100.0 * eq_caught / failed_banks) if failed_banks > 0 else None

            nca_caught = int(fail_df.loc[fail_df["high_noncurrent_to_equity_rank"] <= n, "cert"].nunique())
            nca_pct = (100.0 * nca_caught / failed_banks) if failed_banks > 0 else None

            if prev_reviews is None or prev_caught is None:
                extra_per_bank = None
            else:
                delta_caught = caught - prev_caught
                delta_reviews = reviews - prev_reviews
                extra_per_bank = float(delta_reviews) / float(delta_caught) if delta_caught > 0 else None

            rows.append(
                EraTopNRow(
                    era=era_label,
                    start_year=start_year,
                    end_year=resolved_end,
                    n=n,
                    quarters=quarters,
                    failed_banks=failed_banks,
                    caught=caught,
                    caught_pct=caught_pct,
                    distinct_banks_flagged=distinct_flagged,
                    reviews=reviews,
                    median_lead_days=median_lead,
                    low_equity_caught=eq_caught,
                    low_equity_caught_pct=eq_pct,
                    high_noncurrent_to_equity_caught=nca_caught,
                    high_noncurrent_to_equity_caught_pct=nca_pct,
                    extra_reviews_per_extra_bank=extra_per_bank,
                )
            )
            prev_reviews = reviews
            prev_caught = caught

    return tuple(rows)


def compute_score_bands(
    scored_df: pd.DataFrame,
    edges: Sequence[float] = SCORE_BAND_EDGES,
) -> tuple[ScoreBandRow, ...]:
    """Compute sample size, mean predicted score, and observed 12m failure rate per score band."""
    df = _complete_only(scored_df)
    scores = df["score"].to_numpy() if not df.empty else None
    failed = df["failed_within_12m"].to_numpy() if not df.empty else None

    rows: list[ScoreBandRow] = []
    edge_list = [float(x) for x in edges]
    last_idx = len(edge_list) - 2
    for idx in range(len(edge_list) - 1):
        lo = edge_list[idx]
        hi = edge_list[idx + 1]
        include_high = idx == last_idx
        if scores is None or len(scores) == 0:
            rows.append(ScoreBandRow(lo, hi, include_high, 0, 0, None, None))
            continue
        mask = (scores >= lo) & (scores <= hi if include_high else scores < hi)
        n = int(mask.sum())
        if n == 0:
            rows.append(ScoreBandRow(lo, hi, include_high, 0, 0, None, None))
        else:
            failures = int(failed[mask].sum())  # type: ignore[index]
            mean_score = float(scores[mask].mean())
            observed_rate = float(failures) / float(n)
            rows.append(ScoreBandRow(lo, hi, include_high, n, failures, mean_score, observed_rate))
    return tuple(rows)


def compute_yearly_expected_actual(scored_df: pd.DataFrame) -> tuple[YearlyExpectedActualRow, ...]:
    """Compare expected (`sum(score)`) versus actual failures on each year's last `as_of_date`."""
    import pandas as pd

    df = _complete_only(scored_df)
    if df.empty:
        return ()

    df["_year"] = pd.to_datetime(df["as_of_date"]).dt.year
    rows: list[YearlyExpectedActualRow] = []
    for year, grp in df.groupby("_year", sort=True):
        last_date = max(grp["as_of_date"])
        q_df = grp.loc[grp["as_of_date"] == last_date]
        rows.append(
            YearlyExpectedActualRow(
                year=int(year),
                as_of_date=last_date,
                banks=int(len(q_df)),
                expected_failures=float(q_df["score"].sum()),
                actual_failures=int(q_df["failed_within_12m"].sum()),
            )
        )
    return tuple(rows)


def compute_run_risk_by_year(scored_df: pd.DataFrame) -> tuple[RunRiskYearRow, ...]:
    """Summarize distinct banks assessable, flagged, and failing within 12m/24m per `as_of` year."""
    import pandas as pd

    df = _complete_only(scored_df)
    if df.empty:
        return ()

    has_cutoff = "label_cutoff_date" in df.columns and df["label_cutoff_date"].notna().all()
    horizon_24m = timedelta(days=HORIZON_24M_DAYS)
    df["_year"] = pd.to_datetime(df["as_of_date"]).dt.year

    rows: list[RunRiskYearRow] = []
    for year, grp in df.groupby("_year", sort=True):
        assessable = int(grp.loc[grp["run_risk_assessable"], "cert"].nunique())
        flagged_grp = grp.loc[grp["run_risk_flag"]]
        flagged = int(flagged_grp["cert"].nunique())
        failed_12m = int(flagged_grp.loc[flagged_grp["failed_within_12m"], "cert"].nunique())

        if has_cutoff and all(
            (as_of + horizon_24m) <= cutoff
            for as_of, cutoff in zip(
                grp["as_of_date"].tolist(),
                grp["label_cutoff_date"].tolist(),
                strict=True,
            )
        ):
            f24_certs = flagged_grp.loc[flagged_grp["failed_within_24m"], "cert"]
            failed_24m: int | None = int(f24_certs.nunique())
        else:
            failed_24m = None

        rows.append(
            RunRiskYearRow(
                year=int(year),
                assessable=assessable,
                flagged=flagged,
                failed_within_12m=failed_12m,
                failed_within_24m=failed_24m,
            )
        )
    return tuple(rows)


def compute_case_studies(
    scored_df: pd.DataFrame,
    certs: Sequence[int] = CASE_STUDY_CERTS,
) -> tuple[CaseStudyRow, ...]:
    """Extract last pre-failure quarter and earliest run-risk flag date for specified failed certs."""
    import pandas as pd

    df = _complete_only(scored_df)
    if df.empty:
        return ()

    banks_per_quarter = df.groupby("as_of_date", sort=False)["cert"].count().to_dict()
    rows: list[CaseStudyRow] = []

    for target_cert in certs:
        cert_df = df.loc[df["cert"] == int(target_cert)]
        if cert_df.empty:
            continue
        pre_fail = cert_df.loc[cert_df["failed_within_12m"] & cert_df["label_faildate"].notna()]
        if pre_fail.empty:
            continue

        last_row = pre_fail.sort_values("as_of_date", kind="mergesort").iloc[-1]
        as_of: date = last_row["as_of_date"]
        faildate: date = last_row["label_faildate"]

        flagged_rows = cert_df.loc[cert_df["run_risk_flag"] & (cert_df["as_of_date"] < faildate)]
        first_flag_date = min(flagged_rows["as_of_date"]) if not flagged_rows.empty else None

        raw_name = last_row["name"] if "name" in last_row.index else None
        is_blank = pd.isna(raw_name) or not str(raw_name).strip()
        name = f"CERT {int(target_cert)}" if is_blank else str(raw_name)

        rows.append(
            CaseStudyRow(
                cert=int(target_cert),
                name=name,
                as_of_date=as_of,
                label_faildate=faildate,
                score_rank=int(last_row["score_rank"]),
                banks_scored=int(banks_per_quarter[as_of]),
                equity_to_assets_pct=(
                    _opt_float(last_row["equity_to_assets_pct"])
                    if "equity_to_assets_pct" in last_row.index
                    else None
                ),
                adjusted_equity_to_assets_pct=(
                    _opt_float(last_row["adjusted_equity_to_assets_pct"])
                    if "adjusted_equity_to_assets_pct" in last_row.index
                    else None
                ),
                uninsured_deposits_pct=(
                    _opt_float(last_row["uninsured_deposits_pct"])
                    if "uninsured_deposits_pct" in last_row.index
                    else None
                ),
                run_risk_flag=bool(last_row["run_risk_flag"]),
                lead_days=int((faildate - as_of).days),
                first_run_risk_date=first_flag_date,
            )
        )
    return tuple(rows)


def compute_missed_since_2014(scored_df: pd.DataFrame) -> tuple[MissedBankRow, ...]:
    """Return failed banks since 2014 caught neither by model top 25 nor by `run_risk_flag`."""
    import pandas as pd

    df = _complete_only(scored_df)
    if df.empty:
        return ()

    years = pd.to_datetime(df["as_of_date"]).dt.year
    since_2014 = df.loc[(years >= 2014) & df["failed_within_12m"]].copy()
    if since_2014.empty:
        return ()

    caught_top25 = set(since_2014.loc[since_2014["score_rank"] <= 25, "cert"].tolist())
    caught_run_risk = set(since_2014.loc[since_2014["run_risk_flag"], "cert"].tolist())
    missed_certs = sorted(set(since_2014["cert"].tolist()) - caught_top25 - caught_run_risk)

    rows: list[MissedBankRow] = []
    for cert in missed_certs:
        sub = since_2014.loc[since_2014["cert"] == cert].sort_values("as_of_date", kind="mergesort")
        last_row = sub.iloc[-1]
        faildate = last_row["label_faildate"]
        if faildate is None:
            continue
        raw_name = last_row["name"] if "name" in last_row.index else None
        name = f"CERT {int(cert)}" if pd.isna(raw_name) or not str(raw_name).strip() else str(raw_name)
        raw_stalp = last_row["stalp"] if "stalp" in last_row.index else ""
        stalp = "" if pd.isna(raw_stalp) else str(raw_stalp)

        rows.append(
            MissedBankRow(
                cert=int(cert),
                name=name,
                stalp=stalp,
                as_of_date=last_row["as_of_date"],
                label_faildate=faildate,
                score_rank=int(last_row["score_rank"]),
                best_score_rank=int(sub["score_rank"].min()),
                equity_to_assets_pct=(
                    _opt_float(last_row["equity_to_assets_pct"])
                    if "equity_to_assets_pct" in last_row.index
                    else None
                ),
                noncurrent_assets_to_assets_pct=(
                    _opt_float(last_row["noncurrent_assets_to_assets_pct"])
                    if "noncurrent_assets_to_assets_pct" in last_row.index
                    else None
                ),
                roa=_opt_float(last_row["roa"]) if "roa" in last_row.index else None,
            )
        )
    rows.sort(key=lambda r: (r.label_faildate, r.cert))
    return tuple(rows)


def compute_member_range(complete: pd.DataFrame, n: int = 25, since: int = 2014) -> tuple[int, int] | None:
    """Fewest and most failures caught at `n` by each single model of the average, to show sampling noise."""
    import pandas as pd

    columns = [c for c in complete.columns if c.startswith("score_m")]
    if complete.empty or not columns:
        return None
    recent = complete.loc[pd.to_datetime(complete["as_of_date"]).dt.year >= since]
    caught = []
    for column in columns:
        rank = recent.groupby("as_of_date")[column].rank(ascending=False, method="first")
        caught.append(int(recent.loc[(rank <= n) & recent["failed_within_12m"], "cert"].nunique()))
    return min(caught), max(caught)


def compute_thin_equity(scored_df: pd.DataFrame) -> tuple[ThinEquityRow, ...]:
    """Did banks with almost no reported equity fail within 12 months? Depends on their regulatory capital.

    Reported equity falls when bond prices fall; regulatory capital usually leaves those price moves out.
    A bank can appear in both rows when its regulatory capital crossed 5% between quarters.
    """
    df = _complete_only(scored_df)
    if df.empty or "rbc1aaj" not in df.columns:
        return ()
    return _split_by_capital(df, df["equity_to_assets_pct"].astype(float) <= THIN_EQUITY_PCT)


def compute_hidden_loss_outcomes(scored_df: pd.DataFrame) -> tuple[ThinEquityRow, ...]:
    """How many banks flagged by the hidden-loss check since 2014 failed within 12 months.

    Split by regulatory capital and by whether reported equity already showed the weakness. A bank can appear twice.
    """
    import pandas as pd

    df = _complete_only(scored_df)
    if df.empty or "rbc1aaj" not in df.columns:
        return ()
    flagged = df.loc[df["run_risk_flag"] & (pd.to_datetime(df["as_of_date"]).dt.year >= 2014)]
    strong = flagged["rbc1aaj"].astype(float) > WELL_CAPITALIZED_PCT
    visible = flagged["equity_to_assets_pct"].astype(float) <= THIN_EQUITY_PCT
    rows = []
    for label, mask in (
        ("regulatory capital above 5%, reported equity above 2%", strong & ~visible),
        ("regulatory capital above 5%, reported equity 2% or less", strong & visible),
        ("regulatory capital 5% or less or not reported", ~strong),
    ):
        part = flagged.loc[mask]
        failed = part.loc[part["failed_within_12m"], "cert"].nunique()
        rows.append(ThinEquityRow(label, int(part["cert"].nunique()), int(failed)))
    return tuple(rows)


def _split_by_capital(df: pd.DataFrame, group: pd.Series) -> tuple[ThinEquityRow, ...]:
    import pandas as pd

    recent = pd.to_datetime(df["as_of_date"]).dt.year >= 2014
    thin = df.loc[recent & group]
    capital = thin["rbc1aaj"].astype(float)
    rows = []
    for label, mask in (
        (f"above {WELL_CAPITALIZED_PCT:g}%", capital > WELL_CAPITALIZED_PCT),
        (f"{WELL_CAPITALIZED_PCT:g}% or less", capital <= WELL_CAPITALIZED_PCT),
        ("not reported", capital.isna()),
    ):
        part = thin.loc[mask]
        if len(part) or label != "not reported":
            failed = part.loc[part["failed_within_12m"].astype(bool), "cert"].nunique()
            rows.append(ThinEquityRow(label, int(part["cert"].nunique()), int(failed)))
    return tuple(rows)


def run_backtest(
    scored_df: pd.DataFrame,
    *,
    top_ns: Sequence[int] = DEFAULT_TOP_NS,
    case_study_certs: Sequence[int] = CASE_STUDY_CERTS,
) -> BacktestResult:
    """Run all backtest evaluations over `label_complete` rows of `scored_df`."""
    import pandas as pd

    complete = _complete_only(scored_df)
    cutoff: date | None = None
    if not complete.empty and "label_cutoff_date" in complete.columns:
        valid_cutoffs = [d for d in complete["label_cutoff_date"].tolist() if d is not None]
        if valid_cutoffs:
            cutoff = max(valid_cutoffs)

    if complete.empty:
        headline_caught, headline_failed = 0, 0
    else:
        years = pd.to_datetime(complete["as_of_date"]).dt.year
        fail_2014 = complete.loc[(years >= 2014) & complete["failed_within_12m"]]
        headline_failed = int(fail_2014["cert"].nunique())
        headline_caught = int(fail_2014.loc[fail_2014["score_rank"] <= 25, "cert"].nunique())

    return BacktestResult(
        label_cutoff_date=cutoff,
        complete_quarters=int(complete["as_of_date"].nunique()) if not complete.empty else 0,
        complete_rows=int(len(complete)),
        headline_caught_since_2014=headline_caught,
        headline_failed_since_2014=headline_failed,
        headline_member_range=compute_member_range(complete),
        era_top_n=compute_era_top_n(complete, top_ns=top_ns),
        score_bands=compute_score_bands(complete),
        yearly_expected_actual=compute_yearly_expected_actual(complete),
        run_risk_by_year=compute_run_risk_by_year(complete),
        case_studies=compute_case_studies(complete, certs=case_study_certs),
        missed_since_2014=compute_missed_since_2014(complete),
        thin_equity_since_2014=compute_thin_equity(complete),
        hidden_loss_since_2014=compute_hidden_loss_outcomes(scored_df),
    )
