# Datasheet: `ds.company_fundamentals_pit` and the bitemporal fact table

Table `iceberg.ds.company_fundamentals_pit`, built by `dbt/models/ds/company_fundamentals_pit.sql` (columns:
`dbt/models/ds/_sec_ds.yml`) from `marts.fct_financial_fact`. Owner: data-platform. Consumer: data scientists
building fundamentals-based models that must see only what was public on the prediction date. All figures in
this document were measured on the 2026-12-22 snapshot.

## Purpose

Company fundamentals (revenue, net income, assets, ...) as they were known at each month end, including the
effect of restatements: a model trained on 2018 data sees the numbers filed in 2018, not the corrected ones
published later.

## Sources

| input | source | rows |
|---|---|---|
| `bronze.sec_companyfacts` | SEC EDGAR XBRL `companyfacts.zip`, one row per reported fact | 127,821,103 (18,401 CIKs) |
| `bronze.sec_submissions` | SEC `submissions.zip`, one row per registrant | 998,128 |
| seed `sec_core_concepts` | curated list of 53 (taxonomy, concept, unit) combinations | 53 |

Public domain US government data. Only facts of the curated combinations enter silver: 28,006,220 of 127.8
million bronze rows (21.9 percent). `silver.sec_facts` has 28,004,599 rows; `quarantine.sec_facts` has 1,621
(all reason `duplicate_key`: the same company, concept, unit, period and accession listed twice). No row failed a
cast, date or format rule.

## Bitemporal model

`marts.fct_financial_fact` has one row per **version** of a fact. A fact key is (cik, concept, unit,
period_start, period_end); `period_start` is NULL for balance sheet instants.

- Valid time: the period the value describes, `(period_start, period_end)`.
- Transaction time: `[known_from, known_to)` in filing dates. `known_from` is the first `filed` date at which the
  value was reported. `known_to` is the `filed` date of the next filing reporting a *different* value
  (exclusive), NULL for the current version.
- The SEC repeats a value in every later filing that shows it as a comparative column. Those repeats are not new versions: they collapse to 14,846,178
  versions of 13,904,967 keys.
- Two filings on the same day with different values for one key keep the one with the greatest accession number
  (transaction time has day resolution).

Real example, General Electric (CIK 0000040545), `NetIncomeLoss`, fiscal year ended 2017-12-31:

| version | value (USD) | known_from | known_to | first filing |
|---|---|---|---|---|
| 1 | -5,786,000,000 | 2018-02-23 | 2019-02-26 | 0000040545-18-000014 (10-K) |
| 2 | -8,484,000,000 | 2019-02-26 | open | 0000040545-19-000014 (10-K) |

`ds.company_fundamentals_pit` for GE at 2018-02-28 and 2018-03-31 reports `net_income_fy = -5,786,000,000`
(`fy_period_end` 2017-12-31); the restated figure never appears before 2019-03-31.

### Restatement statistics

A key is restated when its first version has a `known_to`. Of 13,904,967 keys, 836,403 (6.02 percent) have two or
more versions (80,453 have three or more).

| period kind | facts first filed | later restated | share |
|---|---|---|---|
| annual (350 to 380 days) | 1,628,614 | 139,448 | 8.56 % |
| other duration (quarters, YTD) | 6,831,591 | 484,182 | 7.09 % |
| instant (balance sheet) | 5,444,762 | 212,773 | 3.91 % |

By first filing year the annual share ranges from 6.8 % (2025) to 12.9 % (2017); 2026 shows 1.6 % because recent
facts have had little time to be restated (right-censored). Share per metric (annual fiscal-year 10-K values):
operating income 13.2 %, operating cash flow 9.2 %, net income 9.0 %, revenue 8.7 %.
`marts.agg_sec_restatement_year` holds the full table.

## Point in time

A filing is public the day after its filing date (`sec_availability_lag_days`, default 1). A version is visible on
date D when `known_from + 1 <= D < known_to + 1`. The dbt macro `sec_facts_as_of(as_of_expr)` returns the
version of every key known on a date, `sec_fact_visible(alias, as_of_expr)` is the predicate:

```sql
-- what was known about Apple's revenue on 2015-06-30 (run through dbt, or inline the predicate)
select * from ({{ sec_facts_as_of("date '2015-06-30'") }}) where cik = '0000320193' and metric = 'revenue'
-- equivalent plain SQL
select * from iceberg.marts.fct_financial_fact
where cik = '0000320193' and metric = 'revenue'
  and date_add('day', 1, known_from) <= date '2015-06-30'
  and (known_to is null or date '2015-06-30' < date_add('day', 1, known_to))
```

## Grain and columns

One row per company (`cik`) and month end (`as_of_date`) from 2009-06-30 (the first mandatory XBRL year) to the
latest complete month end (2026-11-30): 1,438,475 rows, 16,313 companies, only companies with at least one
curated value known by then. Companies per month end: 23 (2009-06-30), 8,903 (2012-12-31), 7,869 (2016-12-31),
6,776 (2020-12-31), 7,132 (2026-11-30).

- Fiscal-year block: `revenue_fy`, `net_income_fy`, `operating_income_fy`, `operating_cash_flow_fy`,
  `eps_diluted_fy`, all for one `fy_period_end`, the latest fiscal year (10-K, fp FY, 350 to 380 days) known on
  the date. A metric whose latest year differs is NULL, never an older year.
- Balance sheet block: `total_assets`, `total_liabilities`, `total_equity`, `cash` at one `balance_sheet_date`,
  the latest balance sheet (10-K or 10-Q) known.
- Ratios (exact decimal percent, NULL unless all inputs are for the same date): `net_margin_pct`, `roa_pct`
  (net income over total assets *at the fiscal year end*), `liabilities_to_assets_pct`,
  `revenue_growth_yoy_pct` (against the prior fiscal year as known on that date).
- `latest_filed`, `days_since_latest_filing`, `sic_division`.

Money is USD, EPS USD per share. `sic_division` is the company's *current* SIC classification, not point in time.
Values whose period ended more than 730 days before the date are not carried (`sec_max_staleness_days`).

Non-null rows (of 1,438,475): `revenue_fy` 956,343 (66.5 %), `net_margin_pct` 904,726, `roa_pct` 1,143,923,
`revenue_growth_yoy_pct` 882,593, `total_liabilities` 1,152,953 (80.2 %). Revenue is missing for companies
that tag it outside the curated list (many banks and insurers) and total liabilities for filers that report no total.

## Plausibility flags

Filers sometimes tag figures with the wrong scale. Values are never changed; flags mark them. A row is implausible
when |net income| is over 1e9 and over twice the larger of |revenue| and |total assets|, or total assets are over
1e13, or revenue is over 2e12 (larger than any company). Measured: `marts.agg_company_annual.is_plausible` is false
for 78 of 115,156 company-years (`dq_flags`: 77 net income, 1 assets, 0 revenue); `ds.company_fundamentals_pit.has_implausible_value`
is true for 519 of 1,438,475 rows (same rules on the fiscal-year and balance sheet values). Filter on it before
modelling. The BI dashboard uses only plausible rows.

## Concept choice and mapping

56 concepts (seed `dbt/seeds/sec_core_concepts.csv`), chosen to feed this table and `marts.agg_company_annual`:
balance sheet totals, revenue, cost, profit, operating and net income, EPS, operating, investing and financing
cash flow, capex, dividends, buybacks, debt, deposits and loans (banks) and shares outstanding. Several concepts
map to one metric with a priority (for example revenue: `Revenues` 1, `RevenueFromContractWithCustomerExcludingAssessedTax` 2,
`SalesRevenueNet` 4); the pick is a total order: latest period end, lowest priority, most recently filed version, duration closest to 365 days, earliest period start, then the value (`sec_rank_key`; `assert_sec_rank_key_no_ties` proves the value never decides).
The mapping is a judgement: a company using a concept outside the list shows NULL, not a guess.

## Invariants (dbt tests, all passing)

| test | result |
|---|---|
| `assert_sec_row_count_reconciliation` (9) | 100 buckets: manifest expected = bronze, curated bronze = silver + quarantine; submissions 998,128 = silver + quarantine |
| `assert_sec_balance_sheet_tie` (6a) | 834,606 (filing, date) pairs; 1,310 differ: 42 with a zero side, 652 within 1,000 USD (rounding), 107 within 1 %, 546 larger (filer tagging errors, 708 companies). Tolerance: more than 1,000 USD in at most 0.15 % of pairs (measured 0.083 %) |
| `assert_sec_q4_derivation` (6b) | 133,801 filers' (FY, 9M, Q4) triples with a reported Q4: 76.5 % equal exactly, 83.7 % within 1,000 USD, 87.8 % within 2,000 USD or 0.5 %. Tolerance: at least 85 % |
| `assert_sec_bitemporal_integrity` (7a) | 14,846,178 versions: numbering, abutting `known_to`/`known_from`, differing values, one open version per key |
| `assert_sec_pit_replay` (7b) | every restated key: the day before the restatement shows version 1, the day after shows version 2 |
| `assert_sec_ds_point_in_time`, `assert_sec_ds_unique_grain` | nothing dated after `as_of_date`; revenue and assets equal the as-filed visible version; the fiscal year is the latest visible; grain unique |

## Limits

- Proxy statements (DEF 14A, PRE 14A and their variants) do not define versions since 2027-01-01. Their pay table repeats
  annual figures and is often tagged in the wrong scale: 423 of 4,096 annual values differed 500 times or more from the value
  filed before, and became the "current" figure. A trial of the open dataset found this (Schwab's 2025 net income of 8.852
  billion had turned into 8.852 million). `assert_sec_no_proxy_figures` keeps them out. The version counts and the restatement
  table above were measured again on that day; the other figures in this document are from 2026-12-22.

- Cash flow has a second tag since 2027-01-01. Annual reports that lack the total often give the cash flow of continuing operations
  only (`NetCashProvidedByUsedInOperatingActivitiesContinuingOperations`, and the same for investing and financing). It is used with
  priority 2, when there is no total. It leaves out discontinued businesses: in a sample of 8 of the 100 buckets, 114 of 1,248 reports
  with only this tag had such cash flow. This added 284,659 versions (15,130,837 in all). The other 14,846,178 are unchanged, by count and
  checksum. Rows here with `operating_cash_flow_fy` rose from 997,105 to 1,161,127. In 369 rows the fiscal year moved on, because the
  cash flow of a newer year is now known. The counts above are from before this change.

- XBRL starts in 2009; earlier filings do not exist in this data. Annual facts for earlier years appear only as
  comparatives in later filings (their `known_from` is the later filing date).
- IFRS filers (`ifrs-full`, 2.6 million bronze facts) and `us-gaap` concepts outside the 56 are not curated.
- `filed` is the filing date, `known_from` has day resolution; intraday ordering and the SEC acceptance time are
  not used. A 10-K/A that repeats a value is not a new version.
- Fiscal-year labels in `agg_company_annual` use the calendar year of the period end minus 45 days, a heuristic
  for 52/53 week and January year ends.
- A few filers report the same period end under start dates one day apart; both series exist as separate keys,
  and the tie-break above picks one deterministically (for example Coeur Mining FY2011: the full-year 1,021,200,000 over a 355-day 246,911,000).
- Restatement rates for recent years are right-censored.
- Data is as published by the SEC at snapshot time; the archive itself is rebuilt daily, so earlier filings may be
  corrected at the source without a filing date change (such corrections are invisible here).
