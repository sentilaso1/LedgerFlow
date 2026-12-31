# Datasheet: Coinbase trades, 1 minute bars and realized volatility

Tables `iceberg.marts.fct_crypto_trade`, `iceberg.ds.crypto_bars_1m`, `iceberg.ds.crypto_realized_vol`, built by
`dbt/models/marts/fct_crypto_trade.sql`, `dbt/models/ds/crypto_bars_1m.sql` and
`dbt/models/ds/crypto_realized_vol.sql` (column definitions: `dbt/models/marts/_crypto.yml`,
`dbt/models/ds/_crypto_ds.yml`) on top of the streaming table `iceberg.stream.coinbase_trades` (contract
`coinbase_trades`, see `docs/governance/DATA_DICTIONARY.md`). Owner: data-platform. Consumer: data scientists
and analysts working with crypto prices and risk.

## Pipeline

```
Coinbase WebSocket (matches) --+--> producer --> Redpanda topic coinbase.matches --> Spark Structured Streaming
Coinbase REST /trades (gaps) --+    (idempotent)   (2 partitions, key = product)      (30 s micro batches, MERGE)
                                                                                          |
                                         dbt on Trino <-- Iceberg stream.coinbase_trades <-+
```

Compose profile `stream` (with `core`): `redpanda`, `redpanda-init` (creates the topic with 7 days retention),
`coinbase-producer`, `spark-stream`. Source: Coinbase Exchange public feed, no API key.

## Exactly-once argument

Delivery from Coinbase to the table is effectively exactly once, by three layers:

1. The producer is idempotent (`enable.idempotence=true`, `acks=all`), so a broker retry does not duplicate a record.
   Gaps are closed from the REST API (trade ids are consecutive per product) and the producer remembers the last
   delivered id per product in a state file, so a restart backfills what it missed.
2. The sink checkpoints Kafka offsets, so a restart resumes where the last completed batch ended.
3. Each batch is written with `MERGE INTO ... ON (product_id, trade_id) WHEN NOT MATCHED THEN INSERT`. A batch
   replayed after a crash between the Iceberg commit and the checkpoint inserts nothing, and a trade delivered
   twice (WebSocket and REST, or a producer restart) is stored once. The MERGE also bounds `trade_time` so Iceberg can
   prune files, with a one second margin: the WebSocket feed truncates a trade's time and the REST API rounds it, so
   the same trade can differ by a microsecond, and exact bounds would store such a trade twice.

A record that cannot become a valid trade goes to `stream.coinbase_trades_quarantine` with its raw value, the reason and
its Kafka offset. `assert_crypto_sink_reconciles` compares that table with the counts in `stream.sink_batches`.

The first two layers give at-least-once with no loss; the third turns that into exactly one row per trade.
`dbt` checks the result (`assert_crypto_trade_unique`, `assert_crypto_trade_no_gaps`).

## Measured: recovery from long outages (2026-12-22 to 2026-12-29)

The stream was off twice for real reasons: a host reboot (2026-12-22 17:20 to 2026-12-23 15:08 UTC, 21 h 49 min) and a
planned stop of almost six days (2026-12-23 15:25 to 2026-12-29 12:46 UTC). After each one the producer backfilled from the
REST API, starting at the last id it had delivered.

| item | measured (2026-12-29 13:44 UTC) |
|---|---|
| trades | BTC-USD 7,617,722; ETH-USD 1,221,363 (8,839,085 total) over 6 days 21.5 h |
| completeness | for both products, row count = distinct ids = `max(trade_id) - min(trade_id) + 1`: 0 gaps, 0 duplicates |
| from the WebSocket / from REST | 64,504 / 8,774,581 |
| last backfill | 7.9 million trades in 54 min (about 2,400 per second, 4 parallel requests, at most 5 requests per second) |
| records read by the sink | 8,949,285 in 267 batches; 0 invalid |
| records dropped by MERGE | 110,744: 200 re-published on purpose, 544 replayed after the reboot, 110,000 fetched twice (see below) |
| memory during the backfill | producer 50 MiB (limit 256 MiB), Spark up to 1.96 GiB (limit 2 GiB), Redpanda 0.9 GiB |
| bars / volatility rows | 19,860 (9,930 per product, one for every minute of the window) / 19,856 |

Two defects showed up only at this scale, and are fixed:

- The backfill was capped at 5 million trades per gap. BTC-USD was 6,624,158 behind, so the producer skipped 1,624,158
  trades and logged a warning. The saved position was set back and the range fetched again; the cap is now 50 million.
  The 110,000 trades already fetched came in twice and were dropped by the MERGE.
- The MERGE time bounds were exact (see the margin above). Replaying one real trade with both timestamps through the old
  code stored it twice; the fixed code stores it once. No duplicate had reached the real table.

## Measured run (2026-12-22)

Snapshot taken at 16:53 UTC (the stream keeps running, so the live tables hold more). Capture window 16:14:04 to 16:52:55 UTC (38 minutes 51 seconds) with deliberate failures:

| item | measured |
|---|---|
| trades | BTC-USD 33,847; ETH-USD 4,153 (38,000 total, about 16 per second) |
| arrived on the WebSocket / backfilled from REST | 37,875 / 125 (BTC 112, ETH 13) |
| producer restarts (`docker compose restart`) | 3 (16:17:42, 16:18:19, 16:31:00); each backfilled the gap (for example BTC 16 and ETH 1 trades at 16:31) |
| sink stopped | 16:18:21 to 16:22:12 (3 min 51 s); it caught up from the checkpoint with no loss |
| sink killed with `docker kill -s KILL` | 16:40:00, restarted 16:40:21; no duplicate and no loss |
| sink micro batches up to the snapshot (16:53:01) | 68 (`stream.sink_batches`) |
| records read by the sink / rows inserted | 38,200 / 38,000 |
| duplicates dropped by MERGE | 200: I re-published 200 real records already in the topic (via `rpk`) to exercise the dedupe; all 200 were dropped (`already_stored=200`). Apart from that, 0 duplicates occurred naturally: WebSocket and REST ranges never overlapped |
| gaps inside the captured range | 0 per product (`assert_crypto_trade_no_gaps`) |
| end to end latency (`ingested_at - trade_time`) | p50 18.8 s, p95 33.0 s in steady state (16:43 to 16:51, 6,303 trades); including the outages p50 22.9 s, p95 165.6 s, max 271 s (BTC) |
| bars | 78 (39 per product, 37 complete) |
| volatility rows | 74 (37 per product, 27 with a value) |
| memory of the new containers (`docker stats`) | spark-stream 1.53 GiB (limit 2 GiB), redpanda 219 MiB (limit 1.5 GiB), producer 25 MiB (limit 256 MiB) |

Steady-state latency is dominated by the 30 second micro batch (about 15 s on average) plus the commit; the
producer's own lag stayed in single-digit seconds.

## How the tables are rebuilt

`fct_crypto_trade` is incremental. The sink commits every micro batch at once with one `ingested_at`, so a run adds the batches that are
not in the table yet. Bars and volatility are rebuilt in full from it.

Measured on 2027-01-01 with 8,987,062 trades in 280 batches: a full build took 5.8 s, a run with nothing new 1.2 s. After removing the
last three hours (8,059,462 trades), and again after removing one day in the middle (860,089), the next run restored a table with the
same row count and the same checksum over all columns except the derived date as the full build. A first version compared trade ids instead of batches. It
exceeded the memory limit of Trino and was dropped.

**Do not leave deletes in this table.** The two test removals left Iceberg delete files behind. ClickHouse then had to read 14.2 million rows
instead of 9.0 million, and its load ran out of memory. The views stayed on the last good copy. After a full refresh the load took 6.3 s. The
pipeline itself never deletes from this table; after a manual delete, run a full refresh.

SEC facts stay a full rebuild. A new filing also changes older rows, because it closes the version before it, so appending would leave
two current versions.

## Grain and columns

`fct_crypto_trade`: one row per (`product_id`, `trade_id`). `price` and `size` are exact `decimal(24,8)`,
`notional = price * size` is an exact `decimal(38,16)`; the sink stores `decimal(38,12)`, and a test proves
the narrowing rounds nothing. Times are UTC `timestamp(6)`. `side` is the maker side as Coinbase sends it, so
`taker_side` (the aggressor) is its opposite: a maker `sell` means a buyer lifted the offer.

`crypto_bars_1m`: one row per product and minute that has at least one trade (no zero-volume filler bars):
open (lowest `trade_id`), high, low, close (highest `trade_id`), volume, notional, `vwap`, `trade_count`,
`buy_volume` / `sell_volume` by taker side, first and last trade id. `is_partial_bar` marks the first and last
captured minute per product.

`crypto_realized_vol`: one row per product and minute of a complete bar. `log_return = ln(close / previous
close)` when the previous complete bar is the previous minute. `realized_vol_60m_annualised` is the sample
standard deviation of the log returns in the 60 minutes ending at `bar_minute`, times sqrt(525,600) (24/7 market),
as a fraction (0.5 = 50 percent a year); it is NULL while fewer than `crypto_vol_min_returns` (dbt var, 10) returns
are in the window. `n_returns` is the count used. In this run the reported values lie between 0.456 and 0.599.

## Point in time

The row at `bar_minute` m uses only bars up to m, and `available_at = m + 1 minute` is when bar m is complete.
`assert_crypto_vol_point_in_time` recomputes every row from only the bars at or before its minute and compares
count and value (tolerance 1e-7).

## Tests (invariant 8)

- `assert_crypto_trade_unique`: no duplicate (product, trade_id) in the sink table.
- `assert_crypto_trade_no_gaps`: per product the ids between the first and the last captured are all present;
  each failing row is a gap with its size.
- `assert_crypto_bars_reconcile`: per product, bar trade count, volume and notional equal the trades; buy plus
  sell volume equals volume; low <= open, close <= high.
- `assert_crypto_trade_decimal_lossless`, `assert_crypto_trade_row_count`, `assert_crypto_vol_point_in_time`.
- `assert_crypto_sink_reconciles`: every invalid record counted by the sink is in the quarantine table.
- Source freshness on `stream.coinbase_trades.ingested_at` (warn 15 minutes, error 60 minutes).

## Limits

- Only the captured window exists: nothing before 2026-12-22 16:14 UTC.
- Most rows come from the REST backfill, which has no `sequence` or order ids. Those columns are NULL there, and
  `ingest_latency_s` measures the outage, not the pipeline. Filter on `source = 'ws'` to study latency.
- A backfill is capped at 50 million trades per gap (`COINBASE_MAX_BACKFILL_TRADES`). Beyond that the producer logs a
  warning and leaves a hole, which the no-gap test reports.
- `side` is the maker side, not the aggressor; use `taker_side` for buy/sell pressure.
- The first and last minute captured are partial; volatility ignores them. Volatility is not reported before
  10 returns, so early rows are NULL.
- 30 second micro batches create many small Iceberg files (404 data files for 8.8 million rows); compaction
  (`ALTER TABLE ... EXECUTE optimize` in Trino) is not scheduled.
- The marts are rebuilt in full by dbt, which is fine for a day of data, not for months. The models carry the tag
  `stream`; they fail until the stream has created `stream.coinbase_trades`, so use `--exclude tag:stream` on a
  stack that never ran it.
- Prices are the exchange's public matches, not an investable quote, and no fees or latency are modelled.
