# Data science datasheets

Each datasheet describes one data product: purpose, grain, point-in-time rules, splits or coverage, tests and limits.
Read the datasheet before you use a table in a model.

| Datasheet | Tables | Use |
| --- | --- | --- |
| [bank_failure_features.md](bank_failure_features.md) | `ds.bank_failure_features` | Predict whether a US bank fails within 12 months. Point in time, labelled, split by time with an embargo |
| [bank_watch.md](bank_watch.md) | `ds.bank_watch_scores`, `marts.fct_bank_solvency` | Which banks to review first each quarter, with a backtest against simple ratios |
| [county_bank_deposits.md](county_bank_deposits.md) | `marts.fct_county_bank_deposits` | Which bank books which share of the deposits at branches in a county, 1994 to now. For lookup, not a risk ranking |
| [macro_daily.md](macro_daily.md) | `ds.macro_daily`, `ds.bank_failure_features_macro` | Daily Treasury, yield curve and EUR/USD features to join as of a date |
| [company_fundamentals_pit.md](company_fundamentals_pit.md) | `ds.company_fundamentals_pit`, `marts.fct_financial_fact` | Company financial statement values as known on each month end. Bitemporal, with restatements |
| [annual_report_signs.md](annual_report_signs.md) | `ds.annual_report_signs` | Two signs that go with annual reports the company later withdraws, with links to the filings |
| [crypto_bars.md](crypto_bars.md) | `marts.fct_crypto_trade`, `ds.crypto_bars_1m`, `ds.crypto_realized_vol` | One minute OHLCV bars, VWAP and realized volatility from Coinbase trades |

## Rules that hold for every table here

- Every row is known as of its `as_of_date`. Nothing published later is used in a feature; outcome columns are marked as such. dbt tests fail if it is.
- Money is exact (`decimal` or integer with a stated unit).
- Rows that failed a check are in `quarantine`, not dropped.

## How to read the data

- Trino: query `iceberg.ds.<table>`. Use the `data_scientist` user name ([../governance/ACCESS.md](../governance/ACCESS.md)).
  Tables in `published` are views pinned to the last run that passed every check.
- PyIceberg: the baseline notebooks in [`notebooks/`](../../notebooks) read the tables this way.
- Column definitions: the datasheets above and the dbt docs site. [../governance/DATA_DICTIONARY.md](../governance/DATA_DICTIONARY.md) covers the source datasets.

## Notebooks

- `notebooks/01_bank_failure_baseline.ipynb`: baseline models for bank failure with time splits and leakage checks.
- `notebooks/02_macro_ablation.ipynb`: does adding macro features help the bank failure model.

Measured results are in the [results page](../RESULTS.md). The macro features did not help.

## Open datasets

On Hugging Face under CC BY 4.0: [bank failures](https://huggingface.co/datasets/senti12/us-bank-failures-early-warning) and [company fundamentals as known](https://huggingface.co/datasets/senti12/us-company-fundamentals-as-known). The same files are on Kaggle: [banks](https://www.kaggle.com/datasets/duongphamd/us-bank-failures-early-warning), [companies](https://www.kaggle.com/datasets/duongphamd/us-company-fundamentals-as-known).

Two of these tables are packed as files anyone can use without the platform: bank failures and company fundamentals as known on
each date. `python -m ledgerflow.opendata build` writes them to `data/open`, reads them back and refuses a file that fails a check:
labels are worked out again from the failure list, and each annual figure must be a version that was public on its day. Texts and
notebooks are in [docs/open-data](../open-data), the trial in [docs/user-trials](../user-trials/2027-01-01-open-datasets.md).
