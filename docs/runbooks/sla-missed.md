# Runbook: Freshness SLA Missed or Publication Stale

Alerts: `LedgerFlowSlaMissed` (`severity: warning`), `LedgerFlowPublicationStale` (`severity: warning`)

## Symptom

- `LedgerFlowSlaMissed` fires when `ledgerflow_sla_met == 0` (`age_hours > sla_hours` or `observed_at IS NULL`)
  for a contract dataset.
- `LedgerFlowPublicationStale` fires when `ledgerflow_publication_age_seconds` exceeds the domain schedule window
  (`crypto` > 2h, `macro` > 5d, `sec` > 8d, `fdic` > 10d), indicating `published.*` views have not been refreshed.

## Check

1. Inspect `ops.sla_results` for the offending dataset, its evaluation basis (`data_date`, `last_successful_load`,
   or `ingested_at`), and observed timestamp:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec postgres \
  psql -U ledgerflow -d ledgerflow -c \
  "SELECT DISTINCT ON (dataset) run_id, dataset, basis, observed_at, age_hours, sla_hours, met, checked_at
   FROM ops.sla_results
   ORDER BY dataset, checked_at DESC, run_id DESC;"
```

2. Inspect `ops.current_publications` to see when each gold view was last pinned and whether a shared gold table
   (such as `ds.bank_failure_features_macro`) was held back because its co-owner domain failed:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec postgres \
  psql -U ledgerflow -d ledgerflow -c \
  "SELECT domain, table_name, snapshot_id, row_count, reason, published_at
   FROM ops.current_publications
   ORDER BY published_at ASC;"
```

3. If profile `orchestrate` is used, verify that the Airflow scheduler and DAG processor are healthy and that the
   domain DAG (`ledgerflow_fdic`, `ledgerflow_macro`, `ledgerflow_sec`, `ledgerflow_crypto`, or
   `ledgerflow_stream_health`) is unpaused:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile orchestrate ps
```

## Fix

- **Streaming dataset (`coinbase_trades`, 1h SLA on `ingested_at`):** Verify `coinbase-producer` and
  `spark-stream` are running (`docs/runbooks/stream-stalled.md`), then run the `crypto` mart build and publish:

```bash
RUN_ID="crypto-refresh-$(date -u +%Y%m%dT%H%M%SZ)"
python -m ledgerflow.ops start-run --run-id "$RUN_ID" --domain crypto --trigger manual
dbt build --project-dir dbt --profiles-dir dbt --select tag:stream
python -m ledgerflow.ops record-dbt --run-id "$RUN_ID" --results dbt/target/run_results.json
python -m ledgerflow.ops reconcile --run-id "$RUN_ID" --domain crypto
python -m ledgerflow.ops publish --run-id "$RUN_ID" --domain crypto
python -m ledgerflow.ops sla --run-id "$RUN_ID" --domain crypto --strict
python -m ledgerflow.ops finish-run --run-id "$RUN_ID" --status success
```

- **Batch dataset (`macro`, `fdic`, or `sec`):** Ingest new upstream data, rebuild the domain marts, publish, and
  re-evaluate the domain SLA:

```bash
RUN_ID="batch-refresh-$(date -u +%Y%m%dT%H%M%SZ)"
python -m ledgerflow.ops start-run --run-id "$RUN_ID" --domain macro --trigger manual
python -m ledgerflow.ingest treasury
python -m ledgerflow.ingest ecb
dbt build --project-dir dbt --profiles-dir dbt --select staging.macro+
python -m ledgerflow.ops record-dbt --run-id "$RUN_ID" --results dbt/target/run_results.json
python -m ledgerflow.ops reconcile --run-id "$RUN_ID" --domain macro
python -m ledgerflow.ops publish --run-id "$RUN_ID" --domain macro
python -m ledgerflow.ops sla --run-id "$RUN_ID" --domain macro --strict
python -m ledgerflow.ops finish-run --run-id "$RUN_ID" --status success
```

- **Shared table held back (`ds.bank_failure_features_macro`):** Repair whichever co-owner domain (`fdic` or
  `macro`) has `latest_finished_status == 'failed'`, then re-run `publish`.

## Verify

1. Check `ledgerflow_sla_met == 1.0` and updated `ledgerflow_publication_age_seconds`:

```bash
python -m ledgerflow.metrics --once | grep -E "ledgerflow_(sla_|publication_age_seconds)"
```

2. Confirm `LedgerFlowSlaMissed` and `LedgerFlowPublicationStale` resolve in Prometheus.
