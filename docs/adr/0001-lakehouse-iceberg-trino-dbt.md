# 0001. Lakehouse on Iceberg, Trino and dbt

Status: Accepted

## Context

LedgerFlow serves data scientists (point-in-time features) and BI analysts (certified marts) from
public financial data. We need an auditable history of what was known when, schema changes over
decades of reporting, and the same SQL on a laptop and on AWS.

## Decision

Store bronze, silver and quarantine tables as Apache Iceberg tables on S3-compatible storage (MinIO
locally). Query with Trino and transform with dbt-trino into marts and DS feature tables. On AWS the
same tables move to S3 with the Glue Catalog and Athena.

## Consequences

- Open table format: engines (Trino, Spark, DuckDB, PyIceberg) read the same tables.
- Snapshots and time travel give an audit trail and reproducible training sets.
- Schema evolution handles fields that change definition across reporting eras.
- More moving parts locally than a single database (object store, catalog, Trino); mitigated by
  compose profiles that start only what a task needs.

## Alternatives

- Single Postgres warehouse: simplest, but no time travel, weak fit for large append-only history, and
  it does not carry over to the AWS target.
- DuckDB only: excellent for analysis, but no shared multi-user service or catalog for BI tools.
- Delta Lake with Spark SQL: comparable features, but ties SQL access to Spark and has weaker
  engine-neutral support than Iceberg.
- Redshift: managed and capable, but costs money to run, cannot be reproduced locally, and locks the
  SQL dialect to AWS.

## Evidence

None yet. Load and query timings will be added after the first measured runs.
