# LedgerFlow

**A financial data platform on real public data that answers one practical question end to end: which US banks deserve a closer look this quarter, and how many reviews are worth paying for?**

[![ci](https://github.com/sentilaso1/LedgerFlow/actions/workflows/ci.yml/badge.svg)](https://github.com/sentilaso1/LedgerFlow/actions/workflows/ci.yml)
[![docs](https://github.com/sentilaso1/LedgerFlow/actions/workflows/docs.yml/badge.svg)](https://github.com/sentilaso1/LedgerFlow/actions/workflows/docs.yml)

**[Try the replay in your browser](https://sentilaso1.github.io/LedgerFlow/demo/)** · **[Look up a company as known on a day](https://sentilaso1.github.io/LedgerFlow/company/)** · **[See who holds the deposits of a county](https://sentilaso1.github.io/LedgerFlow/county/)** · Open datasets: bank failures ([Hugging Face](https://huggingface.co/datasets/senti12/us-bank-failures-early-warning), [Kaggle](https://www.kaggle.com/datasets/duongphamd/us-bank-failures-early-warning)), company fundamentals as known ([Hugging Face](https://huggingface.co/datasets/senti12/us-company-fundamentals-as-known), [Kaggle](https://www.kaggle.com/datasets/duongphamd/us-company-fundamentals-as-known)) · [Python package](packages/ledgerflow-data/README.md) · [Bank watchlist backtest](https://sentilaso1.github.io/LedgerFlow/bank-watch/) · [Measured results](docs/RESULTS.md) · [Thirteen ideas that did not work](docs/what-did-not-work.md) · [Architecture](docs/ARCHITECTURE.md) · [Getting started](docs/GETTING_STARTED.md) · [Data docs](https://sentilaso1.github.io/LedgerFlow/) · [Roadmap](PLAN.md)

## Why LedgerFlow

Bank failures are rare, and the figures that announce them are public but scattered over 171 quarterly filings, restated
later, and easy to misread with hindsight. LedgerFlow loads the full history from the source, proves that nothing was
lost, keeps what was known on each date, and turns it into a short list that a person can act on. SEC filings,
Treasury data, exchange rates and live crypto trades run through the same platform.

## What it lets you decide

Bank answers are tested on every quarter since 2001, the last row on annual reports from 2016 to 2024. Each January a model learns only from outcomes known by then.

| Question | Answer from the data |
| --- | --- |
| How many banks should we review each quarter? | About 25 in calm years: that list held 44 of the 58 banks that failed since 2014. Going to 100 costs 3,600 more reviews and finds 4 more. Some of those catches rest on the last report before the failure: [without it, 34 of 58](docs/experiments/2026-12-30-first-filed-values.md) |
| Is a model better than one ratio? | In calm years yes: 44 against 39. In the 2007 to 2013 crisis no: 248 against 248 of 509 |
| How early is the warning? | Median 285 days before the failure (2014 on, 25 banks) |
| What does the model miss? | Deposit runs. It ranked Silicon Valley Bank 3,889 of 4,813, safer than most, 71 days before it failed |
| Can that be covered? | Partly. A second check takes bond losses that are disclosed but not booked out of equity. It flagged Silicon Valley Bank 163 days ahead, and missed Signature and First Republic. Adding estimated loan losses [was tested and rejected](docs/experiments/2026-12-30-hidden-loan-losses.md): one more catch, about 100 more false alarms |
| What if rates rise or depositors leave? | A calculator answers for one bank. With 40% of uninsured deposits leaving it explains all three failures of spring 2023, but [152 to 294 other banks per quarter look the same, and nearly all were fine](docs/experiments/2026-12-30-rate-and-run-scenarios.md), so it is not used as a warning |
| Can sound banks that are about to weaken be found a year ahead? | Not well enough. Two attempts beat every single ratio, the better one with 113 banks against 60, but [only 8.6% of its warnings came true](docs/experiments/2026-12-30-early-weakening-second-try.md) and 10% was the mark, so neither was added |
| Which annual reports will the company itself withdraw? | Two signs help without a model: it withdrew figures in the last five years, and it filed more than 105 days after the year end. [With both, 15% were withdrawn within two years; with neither, 3%](docs/experiments/2026-12-30-nonreliance-notices.md) |
| When a bank fails, can the counties it hits be named beforehand? | Not well enough. The scores found 47.3% of them, better than equity alone (38.6%), but [the mark was 50%](docs/experiments/2026-12-31-county-exposure.md). Hit counties lost 4.4 points more of their branches than similar ones in three years; the mark was 5. So there is a lookup table and no ranking |
| Do local house prices and unemployment show a crisis earlier? | No. With them the model found 41 of 170 hit counties at the start of the 2008 crisis, against 40 without, and [figures of the wrong places did just as well](docs/experiments/2026-12-31-local-economy.md) |
| If borrowers stop paying as in the crisis before, does that show who failed from 2008 on? | Partly. The scenario found 144 of 322 failures from the end of 2007; construction loans compared with equity [found 163 without any scenario](docs/experiments/2027-01-01-loan-loss-replay-2008.md) |
| Does the model get better when it sees construction loans? | No. In the test it caught 250 of 509 failed banks of 2007 to 2013 with them and without. [The figure is strong on its own in two crises](docs/experiments/2027-01-01-construction-loans.md), but not inside the model |
| Can a second list see failures two and three years ahead? | No. Of 2,200 places 119 were right, against 120 for the present list and 220 needed. [Tests on the 2008 crisis stop here](docs/experiments/2027-01-01-three-year-list.md) until new outcomes exist |
| Can each bank be tied to the company behind it at the SEC? | Not reliably enough. By tax number, 26 of 30 random links were right in the annual reports, and 28 were needed. [No table was published](docs/experiments/2026-12-31-bank-sec-parents.md) |

The second check was designed after 2023, so its past hits are not proof. To test the list on the future, each quarter's
version is fingerprinted in [docs/watch/forecasts.json](docs/watch/forecasts.json) before the outcomes exist. The [track record](https://sentilaso1.github.io/LedgerFlow/bank-watch/track-record.html) scores it a year later, by rules fixed in advance. The public page names
only banks that have already failed; the current list stays with whoever runs the platform. Method and limits:
[docs/ds/bank_watch.md](docs/ds/bank_watch.md).

## Why the numbers can be trusted

| Guarantee | Evidence |
| --- | --- |
| Nothing lost on the way | Every run counts source against bronze, and every row meant for the clean tables against silver plus quarantine: 127.8 million SEC facts loaded, 28.0 million of them selected for the clean table, and 1.69 million bank filings, difference 0 |
| Agrees with the publisher | Row counts, assets and deposits equal FDIC's own totals on all 171 report dates |
| No knowledge from the future | Every feature carries the date it became usable; dbt tests fail the build otherwise. One known gap: banks correct old reports, and FDIC keeps only the latest version. In seven quarters with early copies, [22 of the top 25 stayed the same](docs/experiments/2026-12-30-first-filed-values.md) |
| Users never see a bad load | Dashboards read pinned snapshots that move only after all checks pass. Deleting one row blocked publishing |
| Failures are rehearsed | Four drills with runbooks; one exposed a real blind spot, now fixed. [What monitoring shows during an outage](docs/RESULTS.md#phase-9-results-monitoring-and-failure-drills-measured-2026-12-29) |

## How it works

```mermaid
flowchart LR
  SRC["FDIC, SEC, Treasury, ECB"] --> ING["Python ingest<br/>counts and hashes"]
  CB["Coinbase"] --> RP["Redpanda"] --> SP["Spark streaming"]
  ING --> ICE["Iceberg lakehouse<br/>Trino + dbt"]
  SP --> ICE
  ICE --> GATE{"Reconcile<br/>and test"}
  GATE -->|pass| PUB["published snapshots"]
  GATE -->|fail| STOP["nothing changes for users"]
  PUB --> WATCH["Bank watchlist"]
  PUB --> BI["Superset dashboards"]
  PUB --> CH["ClickHouse: fast lookups, crypto dashboard"]
  PUB --> DS["Notebooks"]
```

Airflow runs the pipelines, Prometheus and Grafana watch them, and everything runs on one laptop with Docker for $0.
The same tables also ran on AWS (S3, Glue, Athena) [with every value equal](docs/RESULTS.md#the-gold-tables-on-aws-measured-2027-01-01), for about one cent of queries.

![Banking System Health dashboard](docs/img/banking-system-health.png)

## Users and data products

| User | Need | Data product |
| --- | --- | --- |
| Data scientist | Predict bank failure within 12 months | `ds.bank_failure_features` (point-in-time, labelled) |
| Bank analyst, treasurer | Which banks to review this quarter, and how many | `ds.bank_watch_scores`, bank watchlist report |
| County official, regional analyst | Which banks book the deposits at a county's branches, 1994 to now | [`marts.fct_county_bank_deposits`](docs/ds/county_bank_deposits.md) |
| Data scientist | Leak-free company fundamentals | `ds.company_fundamentals_pit` (bitemporal) |
| Financial analyst | Which annual reports to read closely before using the numbers | [`ds.annual_report_signs`](docs/ds/annual_report_signs.md) |
| Data scientist | Macro features for as-of joins | `ds.macro_daily` |
| Data scientist | Market features | `ds.crypto_bars_1m`, `ds.crypto_realized_vol` |
| BI analyst | Banking system health by state and size | Banking System Health dashboard |
| BI analyst | Crypto prices, volume and buyer or seller pressure by the minute | Crypto Market Intraday dashboard, on ClickHouse |
| BI analyst | Merger history, deposit share | `marts.dim_institution` (SCD2), `marts.fct_bank_quarter` |
| BI analyst | Compare company financials | Company Financials Explorer dashboard |
| BI analyst | Treasury liquidity, debt, rates | `marts.fct_treasury_cash_daily`, `marts.fct_public_debt_daily`, `marts.fct_yield_curve_daily` |

Each source dataset has a contract in `ledgerflow/contracts/` with an owner, a freshness limit and quality rules; the generated dictionary is
[docs/governance/DATA_DICTIONARY.md](docs/governance/DATA_DICTIONARY.md). Each data science table has a [datasheet](docs/ds/README.md) with its
grain, rules and limits.

## Data sources

| Domain | Source | Content |
| --- | --- | --- |
| Banking | FDIC BankFind API | Quarterly call reports, institutions, structure events, failures, yearly deposits of every branch |
| Treasury and macro | US Treasury Fiscal Data, Treasury yield CSV, ECB | Daily cash statement, public debt, yield curve, exchange rates |
| Companies | SEC EDGAR bulk company facts | XBRL financial statement facts with filing dates |
| Markets | Coinbase Exchange public API | Real-time BTC-USD and ETH-USD trades |

See [ADR 0002](docs/adr/0002-real-public-data-only.md) for access status and rejected sources.

## Run it

From an empty folder to this quarter's bank watchlist in about 25 minutes on a GitHub Ubuntu machine, 47 on a Windows laptop at home that already had the Docker images.
[Getting started](docs/GETTING_STARTED.md) has the Windows commands and what to install first.

```bash
git clone https://github.com/sentilaso1/LedgerFlow ledgerflow && cd ledgerflow
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ingest,watch]"
python3 -m venv .venv-dbt && .venv-dbt/bin/python -m pip install -r dbt/requirements-dbt.txt
cp .env.example .env
docker compose --env-file .env -f infra/docker-compose.yml --profile core up -d --wait
python -m ledgerflow.quickstart             # load, build, test, publish, score
```

A [monthly workflow](.github/workflows/fresh-install.yml) runs the guide's own commands on an empty machine. The first clean runs, on
Linux and on Windows, produced the same list as the author's machine, byte for byte.

## Develop

```bash
make lint
make test
python -m ledgerflow.contracts --check
```

## License

Code: [MIT](LICENSE). The two open datasets: [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). The public records of the FDIC, SEC, NCUA and other sources keep their own terms.
