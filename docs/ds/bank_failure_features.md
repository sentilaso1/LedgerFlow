# Datasheet: `ds.bank_failure_features`

Table `iceberg.ds.bank_failure_features`, built by `dbt/models/ds/bank_failure_features.sql`
(column-level definitions: `dbt/models/ds/_ds.yml`). Owner: data-platform. Consumer: data scientists.

## Purpose

Train and evaluate early-warning models for "will this US bank fail within the next 12 months?" on real
FDIC call reports and the FDIC failure list. Every row answers: given only what was public on `as_of_date`,
did the bank fail in the following 365 days?

## Grain

One row per (`cert`, `as_of_date`). Each call report in `marts.fct_bank_quarter` yields exactly one row with
`as_of_date = report date + 90 days`. Uniqueness is tested (`assert_ds_unique_grain`).

## Label

`failed_within_12m` is true when the FDIC failure list has `RESTYPE = 'FAILURE'` for the cert with
`as_of_date < faildate <= as_of_date + 365 days`. `label_faildate` and `days_to_failure` describe the first
such failure. `ASSISTANCE` transactions are not failures; they only set `assisted_within_12m`.

`label_cutoff_date` is the date of the latest successful failures snapshot (2026-12-19 for the numbers below).
`label_complete` is true when `as_of_date + 365 <= label_cutoff_date`. Rows with an unclosed label window have
`split = 'unlabelled'` and must not be used for training or evaluation.

## Point-in-time rules

- Features come from the filing itself, plus the filing exactly one year earlier (`prior_year_report_date`,
  matched by date, never by row position) for `asset_growth_1y_pct` and `roa_change_1y`. A missing quarter makes
  those two features NULL.
- A report is assumed public 90 days after its quarter end (`report_availability_lag_days`). Call reports are
  due 30 to 35 days after quarter end and FDIC publishes later; 90 days is a deliberately conservative
  "surely public by" assumption, not a measured publication delay. It is a dbt var, so it can be changed.
- `stalp` and `bkclass` are the values reported in that filing. Nothing is read from the current
  `dim_institution` version, which would leak later changes.
- Enforced by singular dbt tests: `assert_ds_point_in_time`, `assert_ds_label_after_as_of`,
  `assert_ds_no_exited_banks`, `assert_ds_split_embargo`, `assert_ds_label_complete_split`.

## Splits

| split | as_of_date | use |
|---|---|---|
| train | before 2006-01-01 | fit |
| embargo | 2006 | dropped: train labels look 365 days ahead, so this year keeps train label windows from overlapping test |
| test | 2007-01-01 to before 2014-01-01 | evaluate; the 2008-2012 crisis wave |
| oot | 2014-01-01 onward, label complete | out-of-time check in the calm period |
| unlabelled | label window not yet closed | scoring only |

Boundaries are dbt vars (`split_train_end`, `split_test_start`, `split_test_end`). Measured on the 2026-12-19
snapshot:

| split | rows | banks | positives | positive rate |
|---|---|---|---|---|
| train | 1,147,479 | 23,340 | 8,910 | 0.776% |
| embargo | 35,562 | 9,088 | 7 | 0.020% |
| test | 221,996 | 9,124 | 2,009 | 0.905% |
| oot | 256,447 | 6,978 | 184 | 0.072% |
| unlabelled | 21,809 | 4,467 | 19 | 0.087% |
| total | 1,683,293 | 24,042 | 11,129 | |

Positives are bank-quarters, not banks: one failing bank contributes up to four positive rows.

## Exclusions

Banks that failed on or before `as_of_date` are filtered out: they no longer exist when the prediction would
be made. Measured: 3,729 of 1,687,022 `fct_bank_quarter` rows (0.22%), leaving 1,683,293 rows. Of the 3,527
`FAILURE` records, 485 have no certificate in the source and cannot be linked to any report. 1,128 kept rows
(`has_balance_gap`) fail the balance-sheet identity beyond rounding and are flagged rather than removed.

## Known limitations

- `rbc1aaj` and `rbcrwaj` are 0 where the bank did not report them (64,262 and 453,401 rows with positive equity). Read those as missing. The
  watchlist model and the [open dataset](https://huggingface.co/datasets/senti12/us-bank-failures-early-warning) do; the baseline below was
  measured before.

- 1990-91 failures: 18 resolution-era savings institutions kept filing reports after their failure date under
  conservatorship (ADR 0003). The no-exited-banks filter removes those later reports, so those banks only appear before failing.
- ASSISTANCE transactions are not counted as failures, although they signal distress.
- A bank that disappears through a merger or voluntary closure is labelled negative; the FDIC failure list is the only label.
- Label cutoff: failures after the snapshot date are unknown, hence `unlabelled`. `as_of_date` values in the future
  appear in the table for the newest filings, flagged by `label_complete = false`.
- Survivorship is handled by keeping inactive and failed banks in the base table (all banks that ever filed).
- Features are from filings only: no market prices, no text. Macro features (yields, curve slope, public debt,
  EUR/USD) are available as of `as_of_date` in `ds.bank_failure_features_macro` (phase 4); in the measured ablation
  they did not improve the baseline (see `docs/ds/macro_daily.md`). `noncurrent_loans_to_loans_pct` uses
  FDIC `naasset`, which includes other real estate owned, so it overstates a pure noncurrent-loan ratio.
- Values are the call reports as FDIC publishes them today, which include any later amendments by the bank, not
  the figures as first filed. The 90-day lag guards the publication date, not revisions; true as-first-reported
  values would need archived snapshots, which the public API does not offer. Treat metrics as slightly optimistic
  for that reason.
- Positives cluster in time and in a few thousand banks; the crisis wave dominates test, so test metrics reflect
  crisis-era detection and say little about calm periods (see `oot`).

## How to read it

PyIceberg (no Trino needed):

```python
from ledgerflow.ingest import load_settings
from ledgerflow.ingest.bronze import connect

df = connect(load_settings()).load_table("ds.bank_failure_features").scan().to_pandas()
train = df[df["split"] == "train"]
```

Trino SQL:

```sql
select split, count(*) as rows, count_if(failed_within_12m) as positives
from iceberg.ds.bank_failure_features
group by split
order by min(as_of_date);
```

## Baseline results

From `notebooks/01_bank_failure_baseline.ipynb`, written to `reports/bank_failure_baseline_metrics.json`
(fit on train only, `random_state=0`). Top 1% / 5% = the riskiest 1% / 5% of bank-quarters.

| model | split | positives | base rate | ROC AUC | PR AUC | recall top 1% | precision top 1% | recall top 5% | precision top 5% | Brier |
|---|---|---|---|---|---|---|---|---|---|---|
| logistic regression | test | 2,009 | 0.905% | 0.966 | 0.431 | 51.2% | 46.35% | 85.2% | 15.41% | 0.0248 |
| logistic regression | oot | 184 | 0.072% | 0.912 | 0.209 | 71.7% | 5.15% | 78.3% | 1.12% | 0.0034 |
| hist gradient boosting | test | 2,009 | 0.905% | 0.967 | 0.418 | 47.4% | 42.88% | 86.0% | 15.57% | 0.0071 |
| hist gradient boosting | oot | 184 | 0.072% | 0.926 | 0.194 | 73.4% | 5.27% | 81.5% | 1.17% | 0.0006 |

The logistic regression uses `class_weight="balanced"`, so its Brier score is not comparable with the boosted model's.

Leakage checks:

- Label permutation (8 shuffles of train labels, boosted model): test AUC mean 0.468, range 0.306 to 0.674.
  The mean is near 0.5 but single runs vary widely, because positives are concentrated in a few thousand banks
  in extreme feature regions.
- Random 70/30 split of train+test rows: AUC 0.981, against 0.967 for the time split. The random split is
  optimistic by 0.014 AUC (the same banks and the same crisis appear on both sides), a smaller gap than expected.
- Date assertions (train max as_of + 365 < test min as_of; feature report + 90 <= as_of; label after as_of; all
  evaluated rows label-complete) pass.
