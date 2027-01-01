# Runbook: Catalog or Exporter Upstream Source Down

Alert: `LedgerFlowExporterSourceDown` (`severity: critical`)

## Symptom

- Prometheus fires `LedgerFlowExporterSourceDown` because `ledgerflow_exporter_up{source="<source>"} == 0` for at
  least 2 minutes (`source` is one of `postgres`, `trino`, or `redpanda`).
- The exporter continues serving HTTP 200 for healthy sources while omitting stale business gauges from the
  unreachable source.
- When `iceberg-rest` or `objectstore` is down, Trino cannot resolve Iceberg metadata, causing
  `ledgerflow_exporter_up{source="trino"}` to drop to `0`.

## Check

1. Check which upstream source is down from the exporter directly:

```bash
python -m ledgerflow.metrics --once | grep ledgerflow_exporter_up
```

2. Inspect container states across the `core` (and `stream`, if enabled) services:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream ps
```

3. Probe the individual dependency indicated by `source`:

- **`source="trino"` (Iceberg REST catalog, SeaweedFS object store, or Trino coordinator):**

```bash
curl -sf http://127.0.0.1:8181/v1/config
curl -sf http://127.0.0.1:8080/v1/info
docker compose --env-file .env -f infra/docker-compose.yml --profile core logs --tail=60 iceberg-rest trino objectstore
```

- **`source="postgres"` (`ops` metadata database):**

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec postgres \
  pg_isready -U ledgerflow -d ledgerflow
docker compose --env-file .env -f infra/docker-compose.yml --profile core logs --tail=60 postgres
```

- **`source="redpanda"` (Kafka broker):**

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream exec redpanda \
  rpk cluster health
```

## Fix

- **Stopped or unhealthy `iceberg-rest`, `objectstore`, `trino`, or `postgres`:** Bring the `core` profile back up
  and wait for healthchecks (catalog metadata persists in `/tmp/iceberg_catalog.db` on the `iceberg-catalog`
  volume in SQLite WAL mode):

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core up -d --wait
```

- **`SQLITE_BUSY` or hung `iceberg-rest` process:** Restart `iceberg-rest` cleanly, then verify `spark-stream` if
  streaming is active:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core restart iceberg-rest
```

- **Stopped `redpanda` while streaming is expected:** Start the `stream` profile services:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream up -d
```

- **Batch-only environment where `stream` is intentionally stopped:** Set `METRICS_KAFKA_BOOTSTRAP=` (empty) for
  the exporter if Redpanda probing is not desired.

## Verify

1. Confirm Trino can query the Iceberg catalog and round-trip metadata cleanly:

```bash
python scripts/smoke_lakehouse.py
```

2. Confirm `ledgerflow_exporter_up` returns `1.0` for all active sources (note the exporter caches results for up
   to 30 seconds):

```bash
python -m ledgerflow.metrics --once | grep ledgerflow_exporter_up
```

3. To rehearse catalog outage detection and recovery on a local stack:

```bash
python scripts/drills/catalog_down.py --yes
```

The drill restores the catalog at once. To see the alert fire, leave `iceberg-rest` stopped for more than two minutes:

![Alert timeline from outage to recovery](../img/alert-timeline-drill.png)
