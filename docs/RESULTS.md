# Measured results by phase

What each phase loaded, checked and measured, with the date of the measurement. Every number comes from a run on
the local stack against real public data. The short version is in the [README](../README.md).

## Phase 1 results (measured 2026-12-19, local stack)

Every FDIC call report since 1984 goes through landing → bronze → silver/quarantine → marts.

| Table | Rows |
| --- | --- |
| `bronze.fdic_financials` | 1,687,023 (171 report dates, 1984-03-31 to 2026-09-30) |
| `silver.fdic_financials` / quarantine | 1,687,022 / 1 (missing total liabilities) |
| `silver.fdic_history` / quarantine | 182,964 / 2,767 (no certificate number), institution-level events |
| `silver.fdic_institutions` | 27,839 |
| `silver.fdic_failures` | 4,120 (3,527 failures, 593 assistance transactions) |
| `marts.fct_bank_quarter` | 1,687,022 rows, 47 columns |
| `marts.dim_institution` (SCD2) | 71,338 versions for 47,659 institutions |
| `marts.fct_bank_failure` | 4,120 |

Checks:
- Source count = bronze = silver + quarantine for every partition.
- Per report date, the row count and the exact sums of assets and deposits equal FDIC's own server-side aggregates for all 171 dates.
- Assets = liabilities + total equity on every silver row, within 10 thousand USD of rounding. 1,141 rows (0.068%, almost all from 1984–1990 savings institutions) carry a documented gap and are flagged, not dropped. See [ADR 0003](adr/0003-fdic-ingest-and-balance-sheet-identity.md).
- No call reports after a failure date (failures since 1993).
- SCD2 versions have no overlaps and exactly one current version per institution.
- 52 merger events lack two distinct institutions in the FDIC data; this is reported as a warning.

Timing:
- Full financials ingest: 14.3 min for 1.41 GB over the API, which caps request rate.
- Institutions, history and failures: 3.1 min.
- `dbt build` of 40 models and tests: 71 s.

Sanity check against public history: 140 bank failures in 2009, 157 in 2010 and 5 in 2023. Industry assets were $3.38T on 1984-03-31 and $26.95T on 2026-09-30.

## Phase 2 results: `ds.bank_failure_features` (measured 2026-12-19)

This is a point-in-time dataset for predicting whether a bank fails within 12 months. It is built for data
scientists.

**Dataset**
- 1,683,293 rows covering 24,042 banks.
- `as_of_date` = report date + 90 days. Features come only from that filing and the filing exactly one year earlier.
- 3,729 rows are excluded because the bank had already failed by `as_of_date`.

**Splits** (by time, with a one-year embargo so train labels never overlap the test period)

| split | `as_of_date` | rows | positives |
| --- | --- | --- | --- |
| train | before 2006 | 1,147,479 | 8,910 |
| test | 2007 to 2013 | 221,996 | 2,009 |
| out-of-time | 2014 on | 256,447 | 184 |

**Leakage tests (dbt)**
- No feature dated after `as_of_date`.
- Labels fall strictly inside (`as_of_date`, +365 days].
- No bank that had already exited appears.
- The embargo holds.

Baseline from [notebooks/01_bank_failure_baseline.ipynb](../notebooks/01_bank_failure_baseline.ipynb), fit on train
only:

| model | split | ROC AUC | PR AUC | recall in riskiest 5% |
| --- | --- | --- | --- | --- |
| logistic regression | test | 0.966 | 0.431 | 85.2% |
| gradient boosting | test | 0.967 | 0.418 | 86.0% |
| logistic regression | out-of-time | 0.912 | 0.209 | 78.3% |
| gradient boosting | out-of-time | 0.926 | 0.194 | 81.5% |

Leakage checks in the notebook:
- With shuffled train labels, test AUC averages 0.468 over 8 shuffles.
- A random split overstates AUC by 0.014 compared with the time split.

Limits and the full method are in the datasheet: [docs/ds/bank_failure_features.md](ds/bank_failure_features.md).

## Phase 3 results: Superset dashboard "Banking System Health" (measured 2026-12-20)

![Banking System Health](img/banking-system-health.png)

- Certified datasets (Superset `extra.certification`) on `marts.agg_banking_quarter`, `agg_banking_state_quarter`,
  `agg_banking_size_quarter` and `fct_bank_failure`. Ratios (ROA, equity/assets, noncurrent/assets) are saved
  metrics computed from sums, so they stay correct at any filter. Income is year to date in call reports and is
  annualized as `netinc * 4 / quarter number` before ROA.
- 14 charts: 5 latest-quarter KPIs, institutions and assets over time, failures per year with failed assets, ROA and
  noncurrent assets over time, ROA map and table by state, size-class share of assets and institutions, size table.
  Native filters: quarter range, state, size class.
- Latest quarter 2026-09-30, Superset and a direct Trino query agree: 4,284 institutions, USD 26,952.6 bn assets,
  ROA 1.27%, equity/assets 9.58%, noncurrent/assets 0.36%.
- Spot checks from the data itself: 140 failures in 2009 and 157 in 2010 (FDIC's published counts); the two failures
  in 2023 Q1 carry USD 319.4 bn of assets.
- dbt tests reconcile state rows and size rows to the industry row, the industry row to `fct_bank_quarter`, and the
  failures total to `fct_bank_failure`.
- Superset provisioning is code (`infra/superset/provision.py`, idempotent). At phase 3 it created 4 datasets
  and 14 charts; it now creates both dashboards, so the FDIC and SEC pipelines must have published first. Superset 6.1.0 uses about 300 MiB of RAM.

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile bi up -d --wait
# http://localhost:8088  (SUPERSET_ADMIN_USER / SUPERSET_ADMIN_PASSWORD from .env)
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile bi exec superset python /provision/verify.py
```

## Phase 4 results: Treasury and macro (measured 2026-12-22)

Sources loaded into bronze, all at full history:

| Source | Rows | Range |
| --- | --- | --- |
| Daily Treasury Statement, operating cash | 16,874 | from 2005 |
| Daily Treasury Statement, deposits and withdrawals | 494,529 | from 2005 |
| Daily Treasury Statement, debt subject to limit | 40,551 | from 2005 |
| Debt to the Penny | 8,458 days | from 1993 |
| Treasury par yield curve | 9,249 days (100,440 tenor points) | from 1990 |
| ECB reference rates | 267,031 rows | from 1999 |

Load times: 7 min for Treasury and 2.4 min for ECB. Every partition passed the same completeness checks as the FDIC load (source count = landed = bronze, no duplicates). 2,417 ECB rows with an empty value went to quarantine.

Invariants:

- **Cash ledger:** opening + deposits − withdrawals = closing holds within rounding on 5,326 of 5,328 days. The 2 exceptions are named in the test.
- **Continuity:** each day opens at the previous day's closing balance. There are 0 breaks in 5,327 day pairs.
- **Month to date:** published daily totals sum to the month-to-date figure in 104 of 112 month/side pairs. In each of the other 4 months, deposits and withdrawals are off by the same amount, so the net flow is unchanged.
- **DTS debt vs Debt to the Penny:** they agree exactly on 5,325 of 5,328 days.
  - The 3 exceptions are documented source anomalies.
  - This check replaces "DTS month = Monthly Treasury Statement". DTS is on a cash basis and MTS on a budget basis, so that comparison is not an identity.
- **Row counts:** they reconcile in every partition.

`ds.macro_daily` has 13,504 days, from 1990 to now.

- Contents: Treasury yields, curve slope and an inversion flag, public debt and its growth, the TGA cash balance, and EUR/USD.
- Each value is usable from the day after it is published. A test checks this point-in-time rule.
- `ds.bank_failure_features_macro` joins these values to the bank features as of each `as_of_date`.

Measured ablation in [notebooks/02_macro_ablation.ipynb](../notebooks/02_macro_ablation.ipynb), gradient boosting, fixed seed:

| split | ROC AUC without macro | ROC AUC with macro | bootstrap 95% CI of the change |
| --- | --- | --- | --- |
| test | 0.9676 | 0.9637 | −0.0058 to −0.0026 |
| out-of-time | 0.9309 | 0.9218 | −0.0346 to +0.0086 |

Macro features did not help here. They are the same for every bank on a given date, so they mostly encode timing. Datasheet: [docs/ds/macro_daily.md](ds/macro_daily.md).

```bash
python -m ledgerflow.ingest treasury    # DTS, Debt to the Penny, yield curve (reruns skip unchanged years)
python -m ledgerflow.ingest ecb
```

## Phase 5 results: SEC EDGAR company fundamentals, bitemporal (measured 2026-12-22)

![Company Financials Explorer](img/company-financials-explorer.png)

**Ingest.** The SEC bulk files `companyfacts.zip` (1.43 GB) and `submissions.zip` (1.59 GB) are downloaded once, with size and sha256 checks, to a gitignored host folder.

| Table | Rows |
| --- | --- |
| `bronze.sec_companyfacts` | 127,821,103 XBRL facts, 18,401 companies, 0.90 GB of Parquet, 100 CIK buckets each reconciled to its manifest |
| `bronze.sec_submissions` | 998,128 filer records |
| `silver.sec_facts` | 28,430,878 facts for 56 curated concepts, plus 1,621 quarantined duplicates |

Download and load took 23 min.

**Bitemporal model.** `marts.fct_financial_fact` keeps every version of every figure: 15,130,837 versions of 14,168,952 keys. Each version has two time axes:
- the reporting period;
- `known_from` / `known_to`, from the filing date of the version to the filing date of the next different value.

856,061 keys (6.04%) were later restated, 8.60% of annual figures (measured on 2027-01-01, after proxy statements were excluded and the cash flow of continuing operations was added where a report gives no total).

**Example: General Electric, FY2017 net income**

| Filed | Value |
| --- | --- |
| 2018-02-23 | −5,786 M USD |
| 2019-02-26 (restated) | −8,484 M USD |

`ds.company_fundamentals_pit` returns the original −5,786 M USD as of 2018-03-31, because the restatement was not public yet.

**Point-in-time data product.** `ds.company_fundamentals_pit` has 1,438,475 rows (16,313 companies, month ends from 2009-06 to 2026-11).
- Each row holds the latest annual and balance sheet values known on that date, and only values filed at least a day before it.
- Ties between parallel series for the same period resolve deterministically: duration closest to a year, then earliest start. A dbt test makes sure no ties remain.

**Invariants, measured.**
- Assets = liabilities + equity in the same filing: 0.083% of 834,606 pairs differ by more than 1,000 USD (tolerance 0.15%).
- Derived Q4 (fiscal year minus nine months) equals reported Q4 within 2,000 USD or 0.5% in 87.8% of 133,801 cases (floor 85%).
- Versions never overlap, and an as-of query replayed before each restatement returns the original value.
- Row counts reconcile in every bucket.

**Data quality.** Real filer tagging errors are flagged, not changed: 78 of 115,156 company-years in `agg_company_annual` (for example one filer's net income of 1,620 bn USD on 0.1 bn USD of revenue). The dashboard and `has_implausible_value` in the ds table let users exclude them.

**Dashboard.** "Company Financials Explorer" in Superset:
- 10 charts: revenue and net income over fiscal years, net margin by SIC division, assets vs ROA, restatement rates by filing year, top companies.
- Filters: company, ticker, SIC division and fiscal year.

`verify.py` checks all 24 charts of both dashboards and the KPIs against Trino.

**Build time.** A full `dbt build` of 186 models and tests takes about 11 minutes on a 16 GB laptop. The SEC steps run as 20 CIK slices to stay inside Trino's memory.

```bash
# needs SEC_CONTACT_EMAIL in .env (SEC fair-access policy)
python -m ledgerflow.ingest sec
```

## Phase 6 results: Coinbase streaming, exactly once (measured 2026-12-29)

```
Coinbase WebSocket + REST gap backfill -> idempotent producer -> Redpanda -> Spark Structured Streaming -> Iceberg MERGE -> dbt
```

| Check | Measured |
| --- | --- |
| Trades stored | 8,839,085 (BTC-USD 7,617,722, ETH-USD 1,221,363) over 6 days 21.5 h |
| Gaps and duplicates | 0 and 0: row count = distinct ids = id span for both products (Coinbase ids are consecutive) |
| Outages survived | a host reboot (21 h 49 min), a stop of almost 6 days, producer restarts and a `kill -9` of the sink |
| Long backfill | 7.9 million trades in 54 min within the public rate limit, producer memory 50 MiB |
| Repeated records dropped | 110,744 of 8,949,285 read |
| Steady-state latency | p50 18.8 s, p95 33.0 s (30 s micro batches) |

**Data products.** `ds.crypto_bars_1m` (19,860 one-minute OHLCV bars with VWAP and taker buy/sell volume, exact decimals) and
`ds.crypto_realized_vol` (60 minute realized volatility, point in time). Volume and notional reconcile to the trades exactly.

**Nothing is dropped silently.** Unreadable records go to a quarantine table with the reason and Kafka offset.

**Found by checking against the source.** The WebSocket feed and the REST API report the same trade up to one microsecond apart. That
could make a file-pruning condition in the MERGE miss a match and store a trade twice. It was reproduced, then fixed.
Details: [docs/ds/crypto_bars.md](ds/crypto_bars.md).

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream up -d --build
cd dbt && dbt build --profiles-dir . --select tag:stream
```

On a Docker VM with 8 GB, stop `spark-stream` before a full `dbt build`: Trino needs the memory.

## Phase 7 results: Airflow, reconciliation and a publish gate (measured 2026-12-29)

Every domain runs in Airflow 3.4.1 as `ingest -> dbt build -> record results -> reconcile -> publish -> SLA -> report`. Dashboards
read views in the schema `published`, pinned to the Iceberg snapshots of the last run that passed every check
([ADR 0004](adr/0004-write-audit-publish.md)). Runs, reconciliations, test results, SLA checks and publications are
kept in the Postgres schema `ops`; each run also writes a report ([example](ops/sample_run_report.md)).

| Run | Rows reconciled (source = bronze) | Difference | Time |
| --- | ---: | ---: | ---: |
| Treasury and FX | 837,580 | 0 | 6 min 13 s |
| FDIC | 1,904,721 | 0 | 7 min 16 s |
| Coinbase (rebuild from the stream tables) | 8,839,085 | 0 | 52 s |
| SEC (after new archives) | 128,840,074 | 0 | 28 min 6 s |

**Drill: one missing row.** One real row was deleted from the bronze table of the daily public debt. The next run found 8,461 rows
instead of 8,462, two dbt tests failed as well, and nothing was published: the working table had 8,461 rows while users still
read all 8,462. Reloading that year repaired it in 76 s.

**A failure that was not planned.** The first SEC run in Airflow was killed at the 2 GB memory limit while loading. The gate refused to
publish, as designed. The loader kept a separate copy of every repeated date and accession number; sharing them cut the
peak for the failing bucket from 897 MB to 315 MB with identical output, and the rerun passed.

Superset reads `published`: 24 of 24 charts return data and 6 of 6 KPIs match Trino.

Start it with the profiles `core` and `orchestrate` (needs the `AIRFLOW_*` values of `.env.example`), then open http://localhost:8090.
DAGs start paused. Everything runs on one machine with Docker limited to 10 GB, so heavy pipelines take turns.

## Phase 8 results: ClickHouse serving layer (measured 2026-12-29)

ClickHouse 26.8 holds a disposable copy of the published tables for lookups and dashboards; Iceberg stays the source of truth
([ADR 0005](adr/0005-clickhouse-serving-layer.md), [table design](serving/clickhouse.md)). A rebuild loads the idle colour from the
published Iceberg snapshots, compares it with Trino, and only then switches the views. Loading 8,839,085 trades and 14,850,330
versioned SEC facts, plus all 11 checks, took 48 s inside a 2 GB container.

Median of 20 runs, client on the same machine, both engines returning the same rows:

| Query | Trino | ClickHouse |
| --- | ---: | ---: |
| One trade by id | 237 ms | 9 ms |
| Ten largest companies by revenue | 82 ms | 7 ms |
| Net income history of one company | 165 ms | 22 ms |
| Facts of one company as of a date | 187 ms | 29 ms |
| Facts first reported by one filing | 289 ms | 43 ms |
| Annual totals per metric and year | 390 ms | 140 ms |
| Daily volume per product (full scan) | **707 ms** | 1,116 ms |

Trino wins the full scan of trades: the ClickHouse view removes duplicates while reading (`FINAL`). The projection by company cuts the rows
read from 286,720 to 8,192, and the time index on trades from 8.8 to 1.7 million. The indexes on filing number and
publication date did not help in these tests. All results: [reports/clickhouse_bench.json](../reports/clickhouse_bench.json).

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile serve up -d --wait
pip install -e ".[ops]" && python -m ledgerflow.serving rebuild && python -m ledgerflow.serving bench
```

## Phase 9 results: monitoring and failure drills (measured 2026-12-29)

An exporter turns the `ops` tables and the stream state into Prometheus metrics; eight alert rules link to
[runbooks](runbooks), and Grafana shows alerts, reconciliation, freshness and published age first. The rules have their own
tests in CI, and integration tests run the publish logic and the producer against real Postgres and Redpanda containers.

| Drill (`python scripts/drills/<name>.py --yes`) | Result |
| --- | --- |
| `missing_row`: remove one row from a silver table | Difference of 1 detected, publishing refused, row restored |
| `sink_crash`: kill the Spark sink during live trading | Resumed from its checkpoint: 0 duplicates, 0 missing trade ids |
| `poison_message`: send unreadable messages | 2 of 2 quarantined with a reason, 2 of 2 valid rows stored |
| `catalog_down`: stop the Iceberg catalog | Failed at first and exposed a blind spot, now fixed ([postmortem](postmortems/2026-12-29-catalog-outage-looked-healthy.md)) |

Start it with `--profile core --profile observe`, then open Grafana at http://localhost:3000.

**The catalog outage in Grafana (drill, 2027-01-01, UTC).** The catalog was stopped at 02:37:48. The alert was pending from 02:38:10,
fired at 02:40:12 after its two-minute wait, and cleared at 02:41:55, 53 s after the catalog was started again.

![Grafana while the catalog is down](img/monitoring-catalog-outage.png)

![Alert timeline from outage to recovery](img/alert-timeline-drill.png)

The other bars are real too. The live trading feed had been off since 2026-12-29, so its freshness limit was missed and its sink stood still.
The first two short bars are the services starting.

**Late runs (added 2027-01-01).** Each domain run has a time limit in Airflow. In a real run with the limit cut to 15 s for the test, the
late run was recorded within 2 s of the deadline while dbt was still working; a run that finished in time was not reported. Tasks still run
one at a time: a second slot is kept free for this report, which would otherwise wait behind the late task. The last step, from the record to
a firing alert in Prometheus and back, was checked separately with a test record. What to do: [runbook](runbooks/run-late.md).

## Phase 10 results: access roles (measured 2026-12-29)

Trino gives each role only what it needs: analysts read `published`, data scientists also read `ds`, `marts` and `silver`, engineers and
the pipelines write. `python scripts/verify_roles.py` ran 81 real statements as five users: 0 mismatches. ClickHouse has a read-only
`bi` user limited to the `serving` views. The local Trino has no password check, so this shows authorization, not identity
([details](governance/ACCESS.md)).

## Phase 13 results: bank watchlist (measured 2026-12-30)

| Step | Result |
| --- | --- |
| New source data | 1,033,266 rows of bank securities values, 131 quarters, 218 s; source = bronze = silver, difference 0 |
| Cross-check | Total securities equal the sum of their parts and the value in the main call report table, for every bank with equity of its own |
| Gate | The first Airflow run was refused: 17 rows from 4 US branches of foreign banks and one row whose filing is in quarantine broke the new check. The check was scoped to banks with equity, not loosened; the second run published in 3 min 55 s |
| Scores | 724,432 bank-quarters, 104 quarters, 3.5 min on a laptop |
| Decision value | Since 2014, 25 reviews per quarter catch 44 of 58 failures; the better single ratio catches 39. Without the last report before each failure: 34 against 28 (measured again 2027-01-01) |

Method, full table and limits: [ds/bank_watch.md](ds/bank_watch.md).

## Clean machine results (measured 2026-12-30)

The setup guide was run on empty machines, from `git clone` to the bank watchlist.

| Check | Result |
| --- | --- |
| Old guide, as written | Stopped before the watchlist; Superset exited; the first Airflow run on an empty lake could not have built one table |
| New guide, GitHub Ubuntu machine | 22 to 25 min, watchlist and 14 of 14 dashboard charts, 5 of 5 KPIs equal to Trino |
| New guide, Windows laptop, fresh copy and empty storage | 47 min, of which 37 min download |
| Same list everywhere | sha256 of the CSV equal to the list sealed earlier that day, on all three runs |
| First Airflow run on an empty lake | `ledgerflow_fdic`, then `ledgerflow_macro`: both green in 21 min, and the table built from both was published |

What broke and what a newcomer still misread: [user-trials/2026-12-30-fresh-install.md](user-trials/2026-12-30-fresh-install.md).

## Scoring sealed lists, and scenarios (measured 2026-12-30)

| Check | Result |
| --- | --- |
| Scoring rules replayed on 48 past quarters | Same totals as the backtest: 58 failures, 45 on the review list, 44 / 39 / 35 for model and simple ratios; 0 label differences |
| First sealed list (2026-12-29) | Open until 2027-12-29, 3.9 failures expected, no result yet |
| Scenario, 40% of uninsured deposits leave | Calls all three failures of spring 2023, but also 152 to 294 other banks per quarter; 0.12% of such reports were followed by a failure within a year, against 0.07% of others. Kept as a calculator, rejected as a warning |
| Rate step tested on 2022 | Predicted $522B more bond losses, real $682B |

Rules and results: [scoring](experiments/2026-12-30-scoring-the-sealed-list.md), [scenarios](experiments/2026-12-30-rate-and-run-scenarios.md),
[three readers](user-trials/2026-12-30-three-readers.md).

## Early weakening of sound banks (measured 2026-12-30)

A second model that looks for sound banks about to lose capital caught 99 of 401 since 2014, against 60 for the best single ratio and 74 for
the failure score. Only 7.4% of its listings came true and 10% was the mark, so [it was not added](experiments/2026-12-30-early-weakening.md). A [second and last try](experiments/2026-12-30-early-weakening-second-try.md)
with changes over a year and the state of neighbouring banks caught 113, with 8.6% of listings coming true, and was not added either.

## Alerts on sudden rank jumps (measured 2026-12-30)

Since 2014, 2 of 1,098 jumps into the riskiest tenth were followed by a failure (0.18%), against 0.13% for banks at the same rank that did not
jump. [No alert was built](experiments/2026-12-30-rank-jumps.md).

## Company profits that are changed later (first test, measured 2026-12-30)

Of 200 annual reports listed per year from 2016 to 2024, 15.0% had their net income changed by at least 5% within two years, against 8.5% for the best single
figure and 4.01% for all reports. The mark was 15%. This is too close to build on, so [it waits for new filings](experiments/2026-12-30-company-restatements.md).

## Annual reports the company itself withdraws (measured 2026-12-30)

4.04% of annual reports from 2016 to 2024 were followed within two years by a notice that earlier figures can no longer be relied on. Among the 200 a year from the
companies with most earlier notices it was 11.2%, among the 200 latest filings 12.7%, and on a model's lists 13.9%. The model adds too
little, so [the two simple signs are the result](experiments/2026-12-30-nonreliance-notices.md): 14.9% of reports with both signs were withdrawn, 3.0% with neither.
These two are shares of all reports; the shares before them count only reports with a known outcome. On that basis the signs give 19.4% and 3.2%.

## Counties hit by bank failures (measured 2026-12-31)

A county counts as hit when failed banks held 10% or more of its deposits. Lists of 100 counties a year made from the scores, 2001 to 2024, contained 208 of the 440 hit counties that could
have been on them: 47.3%. Past failure rates by equity gave 170 (38.6%). The mark was 50%.
In 285 hit counties the number of bank branches fell 4.4 points more within three years than in similar counties of the same state (95% range 2.1 to 6.8; 0.4 the other way in the three years before). The mark was 5.
[Both were missed, so there is no ranking](experiments/2026-12-31-county-exposure.md), only a [lookup table](ds/county_bank_deposits.md). An independent recomputation gave the same marks.

## House prices and unemployment in the watchlist model (measured 2026-12-31)

Four local figures were added to the 20 of the model. Hit counties found: 205 of 440 against 208, and 41 of 170 against 40 at the start of the crisis. Figures given to the wrong places found 209 on average.
[Nothing was added](experiments/2026-12-31-local-economy.md).

## Banks linked to the SEC company behind them (measured 2027-01-01)

Of 30 random links by tax number 26 were right when checked in annual reports, of 30 by name also 26; 28 were needed. Sixteen known cases had shown no wrong link.
[No table was published](experiments/2026-12-31-bank-sec-parents.md).

## Replay of 2008 by loan losses (measured 2027-01-01)

Failures from 2008 to 2010 in the weakest tenth of December 2007, of 322: scenario with the loss rates of 1991 and 1992 144, construction loans divided by equity plus allowance 163, watchlist score 107.
The scenario missed Washington Mutual, IndyMac, BankUnited, Downey and Corus. [Nothing was added](experiments/2027-01-01-loan-loss-replay-2008.md).

## Construction loans in the watchlist model (measured 2027-01-01)

Two figures on construction and property loans were added to the 20 of the model. Failed banks caught 2007 to 2013: 250 of 509, as before. Since 2014: 44 of 58, as before. Figures exchanged between banks gave 248 on average.
[Nothing was added](experiments/2027-01-01-construction-loans.md).

## A list for two and three years ahead (measured 2027-01-01)

22 December lists of 100 banks, failures between day 366 and day 1096: model trained for this horizon 119 of 2,200 places, present watchlist score 120, construction loans to capital 151 (125 of them on the lists of 2005 to 2009). 220 were needed.
[Nothing was sealed](experiments/2027-01-01-three-year-list.md).

## Company lists sealed, early look (measured 2027-01-01)

200 annual reports filed in 2025 whose profit the model expects to change, sealed before any outcome was looked at. Changed by 2026-12-28: 12, best simple order 11, average of 2016 to 2024 at the same point 21.1.
Behind; [the final count is due in January 2028](experiments/2027-01-01-company-lists-sealed.md).

## Incremental trades, dead-letter topic, ClickHouse dashboard (measured 2027-01-01)

- `marts.fct_crypto_trade`, 8,987,062 trades: full build 5.8 s, a run with nothing new 1.2 s. Two repairs of removed batches gave the checksum of the full build. [Details](ds/crypto_bars.md).
- Drill with a real broker and a real sink: 2 of 2 rejected messages arrived in the dead-letter topic byte for byte, one of them with a byte that is not valid text; 2 of 2 valid trades were stored.
- Crypto Market Intraday dashboard: 11 of 11 charts return rows; trades, traded value and buyer-driven share equal the trades in ClickHouse; typical and quiet hours equal a separate query in Trino.

## The gold tables on AWS (measured 2027-01-01)

All 24 published tables, 33.6 million rows, were copied to Iceberg on S3 and the Glue catalog, checked with Athena, and removed the same hour.
[How it is built and run](../infra/aws/README.md).

- **Same data:** the row count and a hash of every full row are equal in Athena and Trino for 24 of 24 tables. Five analyst questions gave the same answers.
- **Rights:** as the analyst role, deleting rows and creating a table were both refused.
- **Cost:** the whole check read 1.84 GB in 51 queries, $0.011 at list price ($5 per TB). The copy took 1.8 GB of storage for under an hour.
  Figures are computed from bytes read, not taken from a bill.

| Question in Athena (5 runs) | Read | Median time |
| --- | --- | --- |
| Total bank assets, every quarter since 1984 | 7.8 MB | 1.5 s |
| Total bank assets, one year | 0.1 MB | 1.6 s |
| General Electric 2017 profit, as known in March 2018 | 10.4 MB | 1.3 s |
| Ten largest companies by revenue, 2024 | 1.6 MB | 1.2 s |
| Traded value per coin and hour of day | 0.3 MB | 0.9 s |

Athena bills at least 10 MB per query, so each of these costs about $0.00005: 1,000 questions, 5 cents.

What went wrong: PyIceberg refused one table to which columns had been added, because source and copy number their columns differently; columns are now
matched by name. The first destroy failed, since deleting a Glue database also needs a right on the functions in it. After the second, a
search by name and by tag found no LedgerFlow resource left.

## Capital ratios that were not reported (measured 2027-01-01)

The FDIC writes 0 for a ratio a bank did not report. Read as empty instead, a list of 25 finds the same 44 of 58 failed banks since 2014, and 21 of its 25 newest places stay the same.
Not worse, not better; [all four marks hold](experiments/2027-01-01-unreported-capital-ratios.md), so the model uses the correction since 2027-01-01.
From 2007 to 2013 a list of 25 now finds 248 of 509 instead of 250, as many as the better single ratio. The list sealed on 2026-12-29 is unchanged.
