# LedgerFlow

A data platform built entirely on real, public financial data: US banks (FDIC), listed-company filings
(SEC EDGAR), Treasury cash and debt, interest and exchange rates, and live crypto trades (Coinbase).
The output is not just a pipeline but data products that data scientists and BI analysts can use directly.

Status: Phase 1 done (FDIC banking slice, all real data). See [PLAN.md](PLAN.md) for the roadmap.

## Data sources

| Domain | Source | Content |
| --- | --- | --- |
| Banking | FDIC BankFind API | Quarterly call reports, institutions, structure events, failures |
| Treasury and macro | US Treasury Fiscal Data, Treasury yield CSV, ECB | Daily cash statement, public debt, yield curve, exchange rates |
| Companies | SEC EDGAR bulk company facts | XBRL financial statement facts with filing dates |
| Markets | Coinbase Exchange public API | Real-time BTC-USD and ETH-USD trades |

See [ADR 0002](docs/adr/0002-real-public-data-only.md) for access status and rejected sources.

## Users and data products

| User | Need | Data product |
| --- | --- | --- |
| Data scientist | Predict bank failure within 12 months | `ds.bank_failure_features` (point-in-time, labelled) |
| Data scientist | Leak-free company fundamentals | `ds.company_fundamentals_pit` (bitemporal) |
| Data scientist | Macro features for as-of joins | `ds.macro_daily` |
| Data scientist | Market features | `ds.crypto_bars_1m`, `ds.crypto_realized_vol` |
| BI analyst | Banking system health by state and size | Banking System Health dashboard |
| BI analyst | Merger history, deposit share | `marts.dim_institution` (SCD2), `marts.fct_bank_quarter` |
| BI analyst | Compare company financials | Company Financials Explorer dashboard |
| BI analyst | Treasury liquidity, debt, rates | Treasury and Rates dashboard |

Each data product has a data dictionary, owner, update frequency, freshness SLA, quality checks and
example queries. Contracts live in `ledgerflow/contracts/`; the generated dictionary is
[docs/governance/DATA_DICTIONARY.md](docs/governance/DATA_DICTIONARY.md).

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
- Assets = liabilities + total equity on every silver row, within 10 thousand USD of rounding. 1,141 rows (0.068%, almost all from 1984–1990 savings institutions) carry a documented gap and are flagged, not dropped. See [ADR 0003](docs/adr/0003-fdic-ingest-and-balance-sheet-identity.md).
- No call reports after a failure date (failures since 1993).
- SCD2 versions have no overlaps and exactly one current version per institution.
- 52 merger events lack two distinct institutions in the FDIC data; this is reported as a warning.

Timing:
- Full financials ingest: 14.3 min for 1.41 GB over the API, which caps request rate.
- Institutions, history and failures: 3.1 min.
- `dbt build` of 40 models and tests: 71 s.

Sanity check against public history: 140 bank failures in 2009, 157 in 2010 and 5 in 2023. Industry assets were $3.38T on 1984-03-31 and $26.95T on 2026-09-30.

## Run phase 1

```bash
pip install -e ".[dev,ingest]"
docker compose --env-file .env -f infra/docker-compose.yml --profile core up -d --wait
python -m ledgerflow.ingest fdic            # all FDIC datasets; reruns skip unchanged partitions
cd dbt && dbt build --profiles-dir .
```

## Develop

```bash
make lint
make test
python -m ledgerflow.contracts --check
```
