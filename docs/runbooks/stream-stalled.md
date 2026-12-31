# Runbook: Stream Stalled or High Consumer Lag

Alerts: `LedgerFlowSinkStalled` (`severity: critical`), `LedgerFlowConsumerLagHigh` (`severity: warning`)

## Symptom

- `LedgerFlowSinkStalled` fires when `ledgerflow_stream_last_batch_age_seconds > 180` (no committed micro-batch in
  `iceberg.stream.sink_batches` across six 30-second triggers).
- `LedgerFlowConsumerLagHigh` fires when
  `(ledgerflow_stream_topic_last_trade_id - ledgerflow_stream_sink_last_trade_id) > 5000` for `BTC-USD` or
  `ETH-USD`.

## Check

1. Inspect container health and recent logs for `redpanda`, `coinbase-producer`, `spark-stream`, and
   `iceberg-rest`:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream ps
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream logs --tail=80 spark-stream
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream logs --tail=50 coinbase-producer
```

2. Check Redpanda broker health and `coinbase.matches` partition high watermarks:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream exec redpanda \
  rpk cluster health
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream exec redpanda \
  rpk topic describe coinbase.matches -p
```

3. Query the latest committed batches and any quarantined records in Trino:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec trino \
  trino --catalog iceberg --execute \
  "SELECT batch_id, rows_in, rows_invalid, rows_inserted, committed_at
   FROM stream.sink_batches
   ORDER BY committed_at DESC
   LIMIT 10;"
```

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec trino \
  trino --catalog iceberg --execute \
  "SELECT kafka_partition, kafka_offset, reason, quarantined_at
   FROM stream.coinbase_trades_quarantine
   ORDER BY quarantined_at DESC
   LIMIT 10;"
```

## Fix

- **Stopped or OOM-killed `spark-stream`:** Restart `spark-stream`. Spark resumes from
  `/checkpoints/coinbase_sink` and `MERGE INTO stream.coinbase_trades` deduplicates any replayed offsets:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream up -d spark-stream
```

- **Catalog or object store unavailable:** Restore `objectstore` and `iceberg-rest` first
  (`docs/runbooks/catalog-down.md`), then restart `spark-stream`.
- **Large REST backfill in progress after a long outage:** `spark-stream` processes up to `MAX_OFFSETS_PER_TRIGGER`
  (`200,000` records per 30-second micro-batch). While `ledgerflow_stream_last_batch_age_seconds` stays below 60 s
  and `sink_last_trade_id` is climbing on every batch, let the sink drain the backlog without deleting the
  checkpoint volume.
- **Many small Iceberg files slowing MERGE commits:** Run table compaction once the backlog settles:

```bash
python -m ledgerflow.ops maintenance --retention-days 7
```

- **Rejected messages (rows in the quarantine table):** The sink does not stop for them. The same records are in the topic
  `coinbase.matches.dlq` for 30 days, byte for byte, with the headers `reason`, `source_topic`, `source_partition`,
  `source_offset` and `batch_id`. A crash can put a record there twice; the source headers tell which one it is.

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream exec redpanda \
  rpk topic consume coinbase.matches.dlq --offset :end
```

  To replay, first correct the payloads or the parser. A record sent back unchanged is rejected again. Then produce the
  corrected JSON to `coinbase.matches` with the product as key. A trade that is already stored is not added twice:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream exec -T redpanda \
  rpk topic produce coinbase.matches --key BTC-USD < corrected.jsonl
```

## Verify

1. Confirm `ledgerflow_stream_last_batch_age_seconds` drops below 60 seconds and topic/sink `trade_id` values
   converge:

```bash
python -m ledgerflow.metrics --once | grep ledgerflow_stream_
```

2. Confirm zero duplicate keys and zero gaps in `stream.coinbase_trades`:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec trino \
  trino --catalog iceberg --execute \
  "SELECT product_id,
          count(*) AS rows,
          count(distinct trade_id) AS distinct_ids,
          max(trade_id) - min(trade_id) + 1 - count(distinct trade_id) AS missing_ids
   FROM stream.coinbase_trades
   GROUP BY product_id;"
```

3. To rehearse crash recovery and isolated poison-message quarantine on a local stack:

```bash
python scripts/drills/sink_crash.py --yes
python scripts/drills/poison_message.py --yes
```
