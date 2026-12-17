# LedgerFlow

A data platform built entirely on real, public financial data: US banks (FDIC), listed-company filings
(SEC EDGAR), Treasury cash and debt, interest and exchange rates, and live crypto trades (Coinbase).
The output is not just a pipeline but data products that data scientists and BI analysts can use directly.

Status: Phase 0, foundations. See [PLAN.md](PLAN.md) for the roadmap.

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

## Develop

```bash
make lint
make test
python -m ledgerflow.contracts --check
```
