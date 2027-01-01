# ClickHouse serving layer

Apache Iceberg and Trino remain the source of truth for every bronze, silver, quarantine, mart, and data
science table in LedgerFlow. ClickHouse (`clickhouse/clickhouse-server:26.8.79.8`, compose profile `serve`)
is a disposable, read-only serving copy built for low-latency BI dashboards and interactive point lookups.
Dropping its volume loses no data: `rebuild` recreates the entire serving copy from published Iceberg
snapshots and verifies it against Trino before exposing it.

- **Owner:** data-platform.
- **Consumers:** BI dashboards (read-only user `bi` on `serving.*`) and analysts running interactive company,
  filing, or market lookups.
- **Freshness:** rebuilt on demand (`python -m ledgerflow.serving rebuild` or manual Airflow DAG
  `ledgerflow_serving`) from the latest snapshots that passed the write-audit-publish gate in Postgres view
  `ops.current_publications` ([ADR 0004](../adr/0004-write-audit-publish.md)).

## Architecture and blue/green rebuild

ClickHouse holds two physical colour databases (`serving_a` and `serving_b`) and one stable database of views
(`serving`). Dashboards and analysts query only `serving.*`.

```
Postgres ops.current_publications
    |  (snapshot_id, row_count per gold table)
    v
python -m ledgerflow.serving rebuild   [Postgres advisory lock]
    |
    +-- 1. Inspect serving.trades in system.tables -> pick idle colour (serving_a or serving_b)
    +-- 2. DROP / CREATE idle colour, create empty MergeTree tables, materialized view, and dictionaries
    +-- 3. Attach temporary `lake` database (DataLakeCatalog -> iceberg-rest + SeaweedFS)
    +-- 4. Load each table once with SETTINGS iceberg_snapshot_id = <id>, s3_validate_etag_on_read = 0
    +-- 5. Reload dictionaries, DROP `lake`
    +-- 6. Verify idle colour against Trino FOR VERSION AS OF <id>
    +-- 7. CREATE OR REPLACE VIEW serving.* -> idle colour (roll back all views on partial failure)
    +-- 8. Record outcome in Postgres ops.serving_builds
```

If any load, row-count assertion, verification check, or view switch fails, `rebuild` records `status =
'failed'` in `ops.serving_builds`, exits with status `1`, and leaves `serving.*` pointing at the previous
colour.

### Reading Iceberg snapshots directly

ClickHouse attaches the REST catalog only for the duration of a load:

```sql
CREATE DATABASE lake
ENGINE = DataLakeCatalog('http://iceberg-rest:8181/v1', '<key>', '<secret>')
SETTINGS
    catalog_type = 'rest',
    warehouse = 's3://lakehouse/',
    storage_endpoint = 'http://objectstore:8333/lakehouse'
```

- Every column from `DataLakeCatalog` arrives `Nullable`, while `Decimal`, `Date`, and `DateTime64(6)` map
  without precision loss. Loads run with `insert_null_as_default = 0` so an unexpected `NULL` in a
  non-nullable target column fails the build instead of turning into `0` or `''`.
- `SETTINGS iceberg_snapshot_id = <id>` pins each `INSERT INTO ... SELECT` to the exact published snapshot
  recorded in `ops.current_publications`.
- `s3_validate_etag_on_read = 0` is required against SeaweedFS, which otherwise triggers a false `"file was
  replaced during read"` error. Disabling ETag validation on read is safe because Iceberg data files are
  immutable once written and every loaded table is verified against Trino at the same snapshot before the
  views move.

## Memory budget (2 GB container)

The ClickHouse container runs with `mem_limit: 2g`. `infra/clickhouse/config.d/low-memory.xml` caps server
memory at `max_server_memory_usage_to_ram_ratio = 0.8`, shrinks the mark cache (`128 MiB`), index mark cache
(`32 MiB`), and compiled expression cache (`16 MiB`), disables the uncompressed and mmap caches, removes
unused system log tables, and keeps `system.query_log` on a 3-day TTL.

To stay inside the 2 GB budget across the 14.8M-row `marts.fct_financial_fact` copy (a direct load with
`max_memory_usage = 800000000, max_threads = 2` fits inside a 1.2 GB container):

- Load statements run with `max_memory_usage = 900_000_000`, `max_threads = 2`, `max_insert_threads = 1`, and
  external disk spill thresholds `max_bytes_before_external_group_by = 300_000_000` and
  `max_bytes_before_external_sort = 300_000_000`.
- Verification and benchmark queries run with `max_memory_usage = 1_000_000_000`, `max_threads = 2`, and the
  same `300_000_000` external group-by and sort spill thresholds so `FINAL` merges over 14.8M rows cannot
  exhaust RAM.
- The `sec_metric_year` load computes a `lagInFrame` window and `ORDER BY` over annual facts; it runs in 16
  disjoint `cityHash64(cik) % 16 = slice` passes so ClickHouse holds at most one sixteenth of the companies in
  memory at once.

## Security and credential isolation

- The HTTP client (`ledgerflow/serving/client.py`) sends credentials exclusively in the `X-ClickHouse-User`
  and `X-ClickHouse-Key` HTTP headers and rejects `user` or `password` in URL query settings.
- HTTP requests are stateless: per-statement settings (`wait_end_of_query = 1`, `allow_database_iceberg = 1`,
  memory limits, format flags) travel as URL parameters on that request only.
- Statements whose SQL text carries credentials (`CREATE DATABASE lake ...` and `CREATE DICTIONARY ...`) run
  with `secret=True`, which forces `log_queries = 0` on the request and strips the server error body down to
  the numeric ClickHouse error code (or HTTP status) so secret SQL is never logged or raised in exceptions.
  `lake` is dropped in a `finally` block as soon as loading ends.
- Dashboard user `bi` (`infra/clickhouse/users.d/bi.xml`) has `readonly = 1`, `max_memory_usage =
  600_000_000`, `max_execution_time = 30`, `max_threads = 2`, external spill at `300_000_000`, password from
  `CLICKHOUSE_BI_PASSWORD`, and `GRANT SELECT ON serving.*` only. Views in `serving` use
  `DEFINER = CURRENT_USER SQL SECURITY DEFINER`, allowing `bi` to query `serving.*` without direct grants on
  `serving_a.*` or `serving_b.*`.

## Colour database objects (`serving_a` and `serving_b`)

Definitions live in `serving/clickhouse/10_tables.sql`, `20_dictionaries.sql`, and `30_load.sql`. Money and
quantities use exact `Decimal` types everywhere; no floating-point columns exist.

### 1. `trades` (source: `marts.fct_crypto_trade`)

- **Engine and key:** `ReplacingMergeTree(ingested_at) ORDER BY (product_id, trade_id)`, unpartitioned.
- **Why `trade_time` is excluded from the key and partitioning:** Coinbase WebSocket matches truncate
  timestamps while the REST backfill rounds them, so the same trade can arrive one microsecond apart. Putting
  `trade_time` in the sorting key or partition expression would allow duplicate `(product_id, trade_id)` rows
  across parts. Because `trade_id` grows monotonically with time per product, `INDEX idx_trade_time trade_time
  TYPE minmax GRANULARITY 1` restores time-range granule pruning without risking duplicates.
- **Types and codecs:** `product_id`, `side`, `taker_side`, `source` as `LowCardinality(String)`; `price` and
  `size` as `Decimal(24, 8)`; `notional` as `Decimal(38, 16)`; `DoubleDelta, ZSTD(1)` on `trade_id` and
  `trade_time`; `Delta, ZSTD(1)` on non-null `ingested_at`; `ZSTD(1)` on nullable `sequence` and `received_at`
  (ClickHouse does not allow `Delta` on `Nullable` columns).

### 2. `bars_1m`, `bars_1m_mv`, and `bars_1m_v` (checked against `ds.crypto_bars_1m`)

- **Engine and key:** `bars_1m` is `AggregatingMergeTree ORDER BY (product_id, bar_minute)` where `bar_minute`
  is `toStartOfMinute(trade_time)` (`DateTime('UTC')`).
- **States stored by `bars_1m_mv`:** `argMinState(price, trade_id)` (`open`), `maxState(price)` (`high`),
  `minState(price)` (`low`), `argMaxState(price, trade_id)` (`close`), `sumState(size)` (`volume`),
  `sumState(notional)` (`notional`), conditional `sumState` for taker `buy_volume` and `sell_volume`,
  `countState()` (`trade_count`), `minState(trade_id)`, and `maxState(trade_id)`.
- **Finalisation view `bars_1m_v`:** merges every state with `-Merge` and computes `vwap` as
  `CAST(round(sumMerge(notional_state) / nullIf(sumMerge(volume_state), 0), 8) AS Nullable(Decimal(24, 8)))`,
  matching Trino's half-up `decimal(24, 8)` cast in `ds.crypto_bars_1m`.
- **Known materialized-view trap:** a ClickHouse materialized view sees each inserted block *before*
  `ReplacingMergeTree` merges duplicates in the base table, so inserting the same trade twice would double
  count volume, notional, and trade counts in `bars_1m`. Therefore a colour database is never updated in
  place: it is always loaded once into empty tables from a published `marts.fct_crypto_trade` snapshot that
  has already passed uniqueness and gap tests.

### 3. `sec_facts` (source: `marts.fct_financial_fact`)

- **Engine and key:** `MergeTree ORDER BY (metric, cik, period_end, known_from)`, holding every version of
  every curated fact (14.8M rows).
- **Columns and nullability:** `metric`, `concept`, and `unit` are `LowCardinality(String)` (`metric` cannot
  be `NULL` because `marts.fct_financial_fact` inner-joins `sec_core_concepts`); `first_form` and `fp` are
  `LowCardinality(Nullable(String))`; `value` is `Decimal(38, 6)`; dates use `Date32` (`1900-01-01` to
  `2299-12-31`, checked up front by `out_of_range_periods`).
- **Projection and skipping indexes:**
  - `PROJECTION by_company (SELECT * ORDER BY cik, metric, period_end, known_from)` for single-company
    queries that filter on `cik` without naming a `metric`.
  - `INDEX idx_first_accn first_accn TYPE bloom_filter(0.01) GRANULARITY 1` for single-filing accession
    lookups.
  - `INDEX idx_known_from known_from TYPE minmax GRANULARITY 1` for filing-date filters.

### 4. `sec_facts_latest` (derived from `sec_facts`)

- **Engine and key:** `ReplacingMergeTree(version_no) ORDER BY (cik, concept, unit, period_start_key,
  period_end)`.
- **Nullable `period_start` sentinel:** the natural key of a fact in `marts.fct_financial_fact` is `(cik,
  concept, unit, period_start, period_end)`, where balance-sheet instants have `period_start IS NULL`.
  MergeTree sorting keys disallow `NULL` by default, so `period_start_key` maps `NULL` to `2299-12-31` (a
  date no real period can start on because `period_start <= period_end`, and `out_of_range_periods` checks
  `period_start <= 2299-12-30`). `serving.sec_facts_latest` queries the table with `FINAL` and maps
  `2299-12-31` back to `NULL` via `nullIf`.

### 5. `sec_metric_year` (derived from `sec_facts`)

- **Engine and key:** `CollapsingMergeTree(sign) ORDER BY (metric, unit, fiscal_year, cik, concept,
  period_start, period_end)` over annual facts (`duration_days BETWEEN 350 AND 380`), with
  `fiscal_year = toYear(period_end - 45)` matching `marts.agg_company_annual`.
- **Version cancellation:** the sorting key uniquely identifies one annual fact so background merges cancel a
  version only against its own restatement, never across companies or concepts. Using `lagInFrame(value)` over
  `version_no`, version `1` emits `(+1, value)` and each restatement `v > 1` emits `(-1, previous_value)`
  followed by `(+1, value)`, ordered by `(metric, unit, fiscal_year, cik, concept, period_start, period_end,
  version_no, sign)`. Aggregating `sum(value * sign)` and `sum(sign)` equals the exact sum and count of
  current (`known_to IS NULL`) annual facts before or after background merges.

### 6. `company_annual` (source: `marts.agg_company_annual`)

- **Engine and key:** `MergeTree ORDER BY (fiscal_year, cik)` for cross-company screening within a fiscal year
  and company time series. Stores all `Decimal(38, 6)` statement items, `Decimal(24, 10)` ratios
  (`net_margin_pct`, `roa_pct`, `roe_pct`), `restated_fact_count`, `is_plausible`, and `dq_flags`.

### 7. `dict_company` and `dict_institution`

- `company_dim` -> `dict_company` (source: `marts.dim_company`): `PRIMARY KEY cik` (`String`), attributes
  `name`, `primary_ticker`, `sic_division` (`NULL` mapped to `''`), `LAYOUT(COMPLEX_KEY_HASHED())`,
  `LIFETIME(0)`.
- `institution_dim` -> `dict_institution` (source: `marts.dim_institution WHERE is_current`): `PRIMARY KEY
  cert` (`UInt64`), attributes `name` (`institution_name_current`) and `state` (`pstalp`), `LAYOUT(HASHED())`,
  `LIFETIME(0)`.
- Both dictionaries have automatic background reloads disabled (`LIFETIME(0)`) and are loaded explicitly with
  `SYSTEM RELOAD DICTIONARY` during `rebuild`.

## Stable views in `serving`

Defined in `serving/clickhouse/40_serving_views.sql`:

| View | Underlying query | Notes |
| --- | --- | --- |
| `serving.trades` | `SELECT * FROM <colour>.trades FINAL` | Deduplicated trade log |
| `serving.bars_1m` | `SELECT * FROM <colour>.bars_1m_v` | Finalised 1-minute OHLCV + VWAP bars |
| `serving.sec_facts` | `SELECT * FROM <colour>.sec_facts` | Full bitemporal version history |
| `serving.sec_facts_latest` | `SELECT ... FROM <colour>.sec_facts_latest FINAL` | Current version per fact + `company_name` from `dict_company`, `period_start` restored |
| `serving.sec_metric_year` | `SELECT metric, unit, fiscal_year, sum(value * sign) AS total_value, sum(sign) AS fact_count ... HAVING fact_count != 0` | Collapsed annual metric totals |
| `serving.company_annual` | `SELECT * FROM <colour>.company_annual` | Company-year mart |
| `serving.institutions` | `SELECT * FROM <colour>.dict_institution` | Current FDIC institutions lookup |
| `serving.sec_facts_as_of({as_of:Date})` | `SELECT * FROM <colour>.sec_facts WHERE known_from <= {as_of:Date} AND (known_to IS NULL OR {as_of:Date} < known_to)` | Parameterized transaction-time view (`[known_from, known_to)`) |

## Verification and benchmarks

### `verify`

`python -m ledgerflow.serving verify` inspects the live colour, looks up the snapshot IDs recorded for its
latest successful build in `ops.serving_builds`, checks that all eight `serving.*` views target that colour,
and compares ClickHouse with Trino (`FOR VERSION AS OF <snapshot_id>`), printing one status line per check:

1. `trades` (`FINAL`): row count, `sum(size)`, and `sum(notional)` per `product_id`.
2. `bars_1m_v` vs `ds.crypto_bars_1m`: every bar compared row by row across all 14 OHLCV/VWAP/volume/trade-id
   columns.
3. `sec_facts`: total row count and exact `sum(value)`.
4. `sec_facts_latest` (`FINAL`): row count and `sum(value)` against `marts.fct_financial_fact WHERE known_to
   IS NULL`.
5. `sec_metric_year`: `sum(value * sign)` and `sum(sign)` per `(metric, unit, fiscal_year)` against current
   annual versions in `marts.fct_financial_fact`.
6. `company_annual`: row count, `sum(revenue)`, `sum(net_income)`, and `sum(total_assets)`.
7. `dict_company` key count vs `marts.dim_company`.
8. `dict_institution` key count vs `marts.dim_institution WHERE is_current`.
9. General Electric (`cik = '0000040545'`) FY2017 annual `net_income` as of `2018-03-31` and as of
   `2019-03-31` against Trino's bitemporal `marts.fct_financial_fact` answers.

Values are compared as exact normalised decimals, integers, dates, and UTC timestamps; floating-point values
raise a `TypeError`.

### `bench`

`python -m ledgerflow.serving bench --runs 20 --out reports/clickhouse_bench.json` runs a fixed suite of nine
read-only queries on Trino (`iceberg.published.*`) and ClickHouse (`serving.*`) with the ClickHouse query and
uncompressed caches disabled (`use_query_cache = 0`, `use_uncompressed_cache = 0`): 2 warmup runs followed by
`N` timed runs, recording `p50` and `p95` latencies, `read_rows`, `read_bytes` (from `X-ClickHouse-Summary`),
and verifying that both engines return identical rows. It also runs five ClickHouse before/after pairs
toggling `optimize_use_projections = 0/1` and `use_skip_indexes = 0/1`, reporting all cases including queries
where Trino is faster or an index does not prune granules. Query latencies and scan savings are measured by
`bench`.

## Operations

```bash
# Start core lakehouse + ClickHouse serving container
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile serve up -d --wait

# Build idle colour from published snapshots, verify against Trino, and switch serving.* views
python -m ledgerflow.serving rebuild

# Re-verify the live colour against its recorded snapshots
python -m ledgerflow.serving verify

# Run the Trino vs ClickHouse and index before/after benchmark suite
python -m ledgerflow.serving bench --runs 20 --out reports/clickhouse_bench.json
```

### A wrong load

Repair it by fixing Iceberg, publishing and running `rebuild`. Do not repair it with `DELETE FROM` in ClickHouse. Both cases are tested:

- **Trades:** the row disappears from `trades`, but `bars_1m` was already computed from it and keeps the wrong price and volume.
- **Company facts:** the server refuses, because `sec_facts` has a projection. That is welcome: every version must stay for as-of answers.

### Dashboard

The Superset dashboard **Crypto Market Intraday** reads `serving.bars_1m` as the user `bi`: prices, traded value, the traded value of a
typical and a quiet hour, and the hours of the day. An agent tried it in the role of an analyst ([trial](../user-trials/2027-01-01-crypto-dashboard.md)). It is created when Superset starts
(profile `bi`) while ClickHouse is running, and skipped otherwise.

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile serve --profile bi up -d --wait superset

# Every chart returns rows, and the three big numbers equal the trades in ClickHouse
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile serve --profile bi \
  exec superset python /provision/provision_serving.py --check
```

![Crypto Market Intraday dashboard](../img/crypto-market-intraday.png)

### Tests

`tests/integration/test_serving_clickhouse.py` runs the SQL files of this layer on a real ClickHouse in a container, in CI too: exact
bars, the double count of a repeated insert, as-of answers before and after a restatement, yearly totals before and after a merge, the
switch between colours, what a delete leaves behind, and what the user `bi` may not do.

In Airflow, the manual DAG `ledgerflow_serving` (`dags/ledgerflow_serving.py`, paused on creation,
`max_active_runs = 1`) runs `rebuild >> verify`.
