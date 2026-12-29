{% docs __overview__ %}

# LedgerFlow data models

LedgerFlow is a data platform built only on real public financial data:

- US banks (FDIC call reports, institutions, structure events, failures);
- Treasury cash and debt, the yield curve, and ECB exchange rates;
- company filings (SEC EDGAR XBRL facts, with filing dates);
- live Coinbase trades (BTC-USD and ETH-USD).

This site documents the dbt project. The data lives in Apache Iceberg tables and is queried with Trino.

## Layers

| Layer (schema) | What it holds | Who reads it |
| --- | --- | --- |
| `bronze` | Raw data exactly as ingested, with row counts in a manifest. Written by ingestion, not by dbt. | Models in `staging`. |
| `staging` | Views that name and type the bronze columns. | Models in `silver`. |
| `silver` | Rows that passed the data contract. | Marts, data scientists. |
| `quarantine` | Rows that failed a contract check, each with the reason. Nothing is dropped silently. | Engineers. |
| `marts` | Star schema: facts, dimensions (SCD2 for institutions), aggregates. | BI analysts, dashboards. |
| `ds` | Data science tables. Every row is known as of its `as_of_date`. | Data scientists. |
| `published` | Views pinned to the Iceberg snapshots of the last run that passed every check. Not built by dbt. | Dashboards, analysts. |

## Invariants

- **Counts reconcile.** For every load, source rows = bronze rows = silver rows + quarantine rows.
- **Money is exact.** Amounts are `decimal` or integers with a stated unit. Never floating point.
- **Point in time.** A feature in `ds` uses only what was public on its `as_of_date`. Singular tests fail if a
  later value leaks in.
- **Bitemporal facts.** SEC facts keep every version, with the filing date of each (`known_from`, `known_to`),
  so a query "as known on a date" returns the value of that date.
- **Publish only what passed.** A pipeline run moves the `published` views only when no dbt test failed and all
  row counts reconcile.
- **Every gold table has a consumer.** Its description says who uses it, for what, and how fresh it must be.

## How to use this site

1. Use the search box or the project tree on the left to find a model. Start with `marts` or `ds`.
2. Read the description first. It states the grain, the consumer and the freshness.
3. Open **Lineage** (the graph button at the bottom right) to see the sources and the downstream tables.
4. Open the tests of a model to see which invariants are checked.
5. Datasheets for the data science tables are in the repository under `docs/ds/`. The access roles are in
   `docs/governance/ACCESS.md`.

## Limits of this site

The site is built in CI without a connection to the warehouse. It shows the model code, descriptions, tests and
lineage. It does not show the column types or row statistics that dbt normally reads from the warehouse.
Column types are in the data dictionary (`docs/governance/DATA_DICTIONARY.md`), which is generated from the
data contracts.

{% enddocs %}
