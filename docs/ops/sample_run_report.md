# Pipeline Run Report: sec-sec_after_memory_fix

- **Domain:** `sec`
- **Trigger:** `manual`
- **Status:** `success`
- **Started:** `2026-12-29T14:34:48.103043+00:00`
- **Finished:** `2026-12-29T15:02:54.189666+00:00`
- **Duration:** `1686.087s`

## Reconciliation (source = bronze = silver + quarantine)

| Dataset | Source | Bronze | Accountable | Silver | Quarantine | Diff | Status | Note |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- |
| `companyfacts` | 127,841,140 | 127,841,140 | 28,010,300 | 28,008,679 | 1,621 | 0 | `ok` | silver + quarantine reconciled against staging.stg_sec__facts_curated |
| `submissions` | 998,934 | 998,934 | 998,934 | 998,934 | 0 | 0 | `ok` | - |

## dbt Results

Total nodes: **53** (`pass`=35, `success`=18), execution time `480.810s`.

Every dbt node passed without warnings or failures.

## Freshness SLA

| Dataset | Basis | Observed At | Age (h) | SLA (h) | Met |
| --- | --- | --- | ---: | ---: | --- |
| `sec_facts` | `last_successful_load` | `2026-12-29T14:48:03.441088+00:00` | 0.25 | 192.00 | `yes` |
| `sec_submissions` | `last_successful_load` | `2026-12-29T14:55:37.880494+00:00` | 0.12 | 192.00 | `yes` |

## Publication

| Table | Snapshot ID | Rows | Reason | Published At |
| --- | ---: | ---: | --- | --- |
| `ds.company_fundamentals_pit` | `3555252076022711893` | 1,438,484 | `publish` | `2026-12-29T15:02:49.696588+00:00` |
| `marts.agg_company_annual` | `6205466710233494421` | 115,173 | `publish` | `2026-12-29T15:02:49.696588+00:00` |
| `marts.agg_sec_restatement_year` | `6805961093184732152` | 140 | `publish` | `2026-12-29T15:02:49.696588+00:00` |
| `marts.dim_company` | `6223060142172261257` | 998,934 | `publish` | `2026-12-29T15:02:49.696588+00:00` |
| `marts.fct_financial_fact` | `6411403410969458452` | 14,850,330 | `publish` | `2026-12-29T15:02:49.696588+00:00` |
