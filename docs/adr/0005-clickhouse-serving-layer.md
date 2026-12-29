# 0005. ClickHouse serving layer with blue/green snapshot rebuilds

Status: Accepted

## Context

Apache Iceberg and Trino are the source of truth in LedgerFlow ([ADR 0001](0001-lakehouse-iceberg-trino-dbt.md)),
and consumers read snapshot-pinned views in `iceberg.published` that advance only after dbt tests and
row-count reconciliations pass ([ADR 0004](0004-write-audit-publish.md)). Trino over Iceberg handles full-lake
builds, cross-domain joins, and point-in-time feature generation well, but interactive BI filters, single-row
trade lookups, company history lookups, and repeated aggregations over the 14.8M-row bitemporal SEC fact table
benefit from a local MergeTree serving engine with primary-key ordering, projections, skipping indexes, and
in-memory dictionaries.

Any serving copy must obey four constraints:

- Iceberg and Trino stay the single source of truth; the serving store must be completely disposable and never
  expose unpublished or unverified data.
- Money and market quantities must remain exact decimals (`Decimal(24, 8)`, `Decimal(38, 16)`,
  `Decimal(38, 6)`), never floating point.
- The ClickHouse container is capped at 2 GB of RAM alongside the rest of the local compose stack.
- Credentials for the object store, catalog, and database users must never appear in committed files, URLs,
  query logs, or exception messages.

## Decision

- Run `clickhouse/clickhouse-server:26.8.79.8` under an optional compose profile `serve` with a 2 GB memory
  limit, reduced mark and expression caches, uncompressed cache disabled, noisy system logs removed,
  `system.query_log` retained with a 3-day TTL (`infra/clickhouse/config.d/low-memory.xml`), and a read-only
  `bi` user restricted to `SELECT ON serving.*` with memory and execution-time caps
  (`infra/clickhouse/users.d/bi.xml`).
- Maintain two physical colour databases (`serving_a`, `serving_b`) and one view database (`serving`) whose
  views use `DEFINER = CURRENT_USER SQL SECURITY DEFINER`.
- Drive rebuilds (`python -m ledgerflow.serving rebuild`, orchestrated manually by Airflow DAG
  `ledgerflow_serving`) from Postgres `ops.current_publications` under a Postgres advisory lock:
  1. Drop and recreate the idle colour database.
  2. Attach a temporary `lake` database using ClickHouse's `DataLakeCatalog` over `http://iceberg-rest:8181/v1`
     and `http://objectstore:8333/lakehouse`, load each table once with `SETTINGS iceberg_snapshot_id = <id>,
     s3_validate_etag_on_read = 0`, reload dictionaries, and drop `lake` immediately.
  3. Bound memory on loads and `FINAL` reads with explicit `max_memory_usage`, `max_threads = 2`, and external
     group-by/sort spill thresholds, and load the `CollapsingMergeTree` table `sec_metric_year` in 16
     `cityHash64(cik)` slices.
  4. Verify the idle colour against Trino `FOR VERSION AS OF <id>` on exact decimal sums, row counts, bar-by-bar
     equality on `bars_1m` vs `ds.crypto_bars_1m`, dictionary key counts, and General Electric (`0000040545`)
     FY2017 net income point-in-time answers as of `2018-03-31` and `2019-03-31`.
  5. Switch `serving.*` views with `CREATE OR REPLACE VIEW` only after every check passes, rolling already-moved
     views back to the previous colour if a view switch fails partway, and record the build in
     `ops.serving_builds`.
- Exercise complementary ClickHouse table engines where each fits the data shape: `ReplacingMergeTree` for
  `trades` (keyed by `(product_id, trade_id)` without `trade_time`, pruned by a `minmax` index) and
  `sec_facts_latest` (mapping nullable `period_start` to sentinel `2299-12-31`), `AggregatingMergeTree` +
  materialized view for `bars_1m` (loaded once per colour to avoid duplicate-insert double counting),
  `MergeTree` with projection `by_company` and `bloom_filter`/`minmax` skipping indexes for `sec_facts`,
  `CollapsingMergeTree(sign)` for `sec_metric_year`, `MergeTree` for `company_annual`, hashed dictionaries
  `dict_company` and `dict_institution`, and parameterized view `serving.sec_facts_as_of({as_of:Date})`.
- Communicate with ClickHouse over stdlib `urllib` using `JSONCompactStrings` (preserving exact decimal text)
  and `X-ClickHouse-User` / `X-ClickHouse-Key` headers, disabling `log_queries` and scrubbing server messages
  for credential-bearing DDL.

## Consequences

- Failed loads or verification mismatches are invisible to readers: `serving.*` stays on the previous verified
  colour, and wiping the ClickHouse volume requires only a `rebuild`.
- Two colours hold up to two copies of the serving subset on disk between rebuilds, and switching multiple
  views via `CREATE OR REPLACE VIEW` takes a brief sequence of metadata statements rather than a single
  multi-view transaction (mitigated by rolling views back on partial error and checking all view targets).
- Serving data lags `iceberg.published` until a rebuild runs; `bench` warns whenever `ops.current_publications`
  has advanced past the live build's recorded snapshots.
- `s3_validate_etag_on_read = 0` works around SeaweedFS's false ETag mismatch error while relying on Iceberg
  file immutability and post-load Trino verification for integrity.

## Alternatives

- Query Trino directly for all interactive dashboards and point lookups: keeps a single SQL engine, but every
  lookup and cold dashboard filter goes through Trino planning and S3 Parquet reads without primary-key sparse
  indexes, projections, or in-memory dictionaries.
- Incremental streaming inserts into ClickHouse tables with materialized views: faster freshness for trades,
  but ClickHouse materialized views process each inserted block before `ReplacingMergeTree` deduplicates, so
  any replayed batch or WebSocket/REST overlap would double count `bars_1m` aggregates. Single-shot blue/green
  loads from unique published snapshots eliminate that failure mode.
- Materializing every serving summary as extra dbt tables in Iceberg: duplicates logic in batch runs without
  giving low-latency point lookups or parameterized point-in-time views.
- `ATOMIC` database `RENAME DATABASE` swaps instead of view switching in `serving`: requires elevated DDL
  privileges across database renames and breaks active queries referencing the swapped database during rename,
  whereas `SQL SECURITY DEFINER` views in `serving` keep a fixed grant surface (`GRANT SELECT ON serving.*`)
  for the `bi` user.

## Evidence

- Verified on `clickhouse-server 26.8.79.8` against this stack:
  - `DataLakeCatalog` over `http://iceberg-rest:8181/v1` and `http://objectstore:8333/lakehouse` with
    `SETTINGS iceberg_snapshot_id = <id>, s3_validate_etag_on_read = 0` maps `Decimal`, `Date`, and
    `DateTime64(6)` without precision loss.
  - `INSERT INTO ... SELECT ... SETTINGS max_memory_usage = 800000000, max_threads = 2` loads the 14.8M-row
    `marts.fct_financial_fact` table inside a 1.2 GB container.
- Trino-vs-ClickHouse query p50/p95 latencies and ClickHouse projection and skipping-index `read_rows` /
  `read_bytes` deltas are measured by `bench` (`python -m ledgerflow.serving bench --runs 20 --out
  reports/clickhouse_bench.json`).
