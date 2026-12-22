# Datasheet: `ds.macro_daily`

Table `iceberg.ds.macro_daily`, built by `dbt/models/ds/macro_daily.sql` (column definitions:
`dbt/models/ds/_macro_ds.yml`). Owner: data-platform. Consumer: data scientists adding macro context to models.
A second table, `ds.bank_failure_features_macro`, is `ds.bank_failure_features` with these columns joined on.

## Purpose

Point-in-time macro features for any model keyed by a prediction date: Treasury cash, public debt, the Treasury
yield curve and the EUR/USD rate, all from real public sources.

## Grain

One row per calendar day (`as_of_date`) from 1990-01-01 to the newest source date (2026-12-21 on the
2026-12-22 snapshot, 13,504 rows). Uniqueness and the absence of gaps are tested
(`assert_macro_daily_spine`, dbt `unique` on `as_of_date`).

## Sources, units and coverage

| feature group | source (silver, mart) | unit | first usable `as_of_date` |
|---|---|---|---|
| `tga_*` | Daily Treasury Statement, operating cash balance (`fct_treasury_cash_daily`) | USD billions | 2005-10-04 (30 day change 2005-11-03) |
| `debt_*` | Debt to the Penny (`fct_public_debt_daily`) | USD trillions | 1993-04-02 (1 year growth 1994-04-02) |
| `y_*`, `slope_*`, `curve_inverted_10y_3m` | Treasury par yield curve (`fct_yield_curve_daily`) | percent per year, slopes in percentage points | 1990-01-03 |
| `usd_per_eur`, `eur_usd_change_30d_pct` | ECB euro reference rates (`fct_fx_daily`) | USD per EUR, percent | 1999-01-05 (30 day change 1999-02-04) |

Coverage gaps inside the history: `y_30y` is missing from 2002-02-19 to 2006-02-08 (Treasury did not publish
it); a feature is NULL where its source has no value. ECB lists 2,417 currency-days with an empty value (62 of them USD), which go
to quarantine; the carry-forward then holds the previous USD rate.

## Availability lag and point in time

A value observed on date `d` is usable from `d + macro_availability_lag_days` (dbt var, default 1): the
Daily Treasury Statement, Debt to the Penny and the yield curve describe the close of a day and are published
after it, and the ECB reference rate is published in the afternoon. One day is a deliberately simple
"surely public by the next day" assumption, not a measured publication delay. A row carries the latest value
usable on its `as_of_date`, carried forward over weekends, holidays and gaps, and the `*_obs_date` columns say
which day was observed. Enforced by `assert_macro_daily_point_in_time`: every observation date plus the lag is on
or before `as_of_date`, no newer observation was already usable, and a value is NULL exactly when its
observation date is.

## Columns

| column | meaning |
|---|---|
| `as_of_date` | calendar day the row is valid on |
| `tga_obs_date`, `tga_close_usd_bn`, `tga_change_30d_usd_bn` | closing balance of the Federal Reserve Account / Treasury General Account, and its change over 30 days |
| `debt_obs_date`, `debt_held_public_usd_tn`, `debt_total_usd_tn`, `debt_total_growth_1y_pct` | debt held by the public, total public debt, and growth of total debt over one calendar year |
| `yield_obs_date`, `y_3m`, `y_2y`, `y_10y`, `y_30y` | par yields |
| `slope_10y_2y_pp`, `slope_10y_3m_pp`, `curve_inverted_10y_3m` | y_10y minus y_2y, y_10y minus y_3m, and true when the second is negative |
| `fx_obs_date`, `usd_per_eur`, `eur_usd_change_30d_pct` | ECB USD per EUR and its 30 day percent change |

Levels (balances, debt, yields, FX) are exact decimals; the growth and change columns are doubles (model inputs).
The 30 day and 1 year comparisons use the carried-forward value of the same table 30 days / one calendar year
earlier, so they too only use values that were public.

## How to join as of

Join on the prediction date: `... JOIN ds.macro_daily m ON m.as_of_date = t.as_of_date`. Each row is already as of
its date, so no further lag is needed. `ds.bank_failure_features_macro` does this for the bank failure dataset
(`as_of_date` = report date + 90 days). Prediction dates before 1990-01-01 or after the last macro date get NULL
macro columns (bank features exist back to 1984, so their earliest rows have no macro values).

## Known limitations

- Macro values are identical for every bank on a date: they carry timing information, not bank-specific signal.
- Cash balance history before the 2022-04-18 Daily Treasury Statement layout is built from the Federal Reserve
  Account lines; see `dbt/models/marts/fct_treasury_cash_daily.sql` and the ledger invariant test for two real
  source anomalies (2015-02-17 and 2016-02-08).
- The Debt to the Penny dated 2019-04-02 carries the figures the Daily Treasury Statement reports for
  2019-04-03, and 2019-04-03 has no row (`assert_treasury_debt_matches_penny`).
- Treasury cash features start in 2005-10, after most of the bank failure train window begins, so the ablation
  notebook leaves them out.

## Measured use: bank failure ablation

`notebooks/02_macro_ablation.ipynb` (metrics in `reports/macro_ablation_metrics.json`) adds `y_10y`,
`slope_10y_3m_pp`, `curve_inverted_10y_3m`, `debt_total_growth_1y_pct` and `usd_per_eur` to the phase 2 gradient
boosting model (same split and settings). Macro features did not help: test ROC AUC 0.9676 without and 0.9637 with
(delta -0.0039, bootstrap 95% interval over banks -0.0058 to -0.0026); out-of-time ROC AUC 0.9309 and 0.9218
(delta -0.0091, interval -0.0346 to +0.0086, and the delta changes sign across seeds 0, 1, 2). Permutation
importance of every macro feature on test is about zero.
