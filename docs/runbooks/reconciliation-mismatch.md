# Runbook: Reconciliation Mismatch

Alert: `LedgerFlowReconciliationMismatch` (`severity: critical`)

## Symptom

- Prometheus fires `LedgerFlowReconciliationMismatch` because `ledgerflow_reconciliation_difference_rows != 0`
  or `ledgerflow_reconciliation_ok == 0` for one or more datasets.
- `python -m ledgerflow.ops publish` refuses to move `iceberg.published.*` views to the new snapshot, so BI and
  data science consumers stay pinned to the last verified snapshot while the broken run is investigated.

## Check

1. Inspect the latest reconciliation rows in Postgres `ops.reconciliation_results`:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec postgres \
  psql -U ledgerflow -d ledgerflow -c \
  "SELECT DISTINCT ON (dataset) run_id, dataset, source_rows, bronze_rows, accountable_rows,
          silver_rows, quarantine_rows, difference, status, note, checked_at
   FROM ops.reconciliation_results
   ORDER BY dataset, checked_at DESC, run_id DESC;"
```

2. Compare manifest expectations in `iceberg.bronze.ingest_manifest` against bronze, silver, and quarantine
   counts in Trino (replace `<dataset>` and `<table>` with the failing dataset):

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec trino \
  trino --catalog iceberg --execute \
  "SELECT dataset, partition, expected_rows, bronze_rows, status, finished_at
   FROM bronze.ingest_manifest
   WHERE dataset = '<dataset>'
   ORDER BY finished_at DESC
   LIMIT 20;"
```

3. For domain `crypto` (`coinbase_trades:<product>` or `coinbase_trades_quarantine`), check whether new streaming
   micro-batches arrived after the dbt mart build or whether `stream.sink_batches.rows_invalid` diverges from
   `stream.coinbase_trades_quarantine`:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec trino \
  trino --catalog iceberg --execute \
  "SELECT (SELECT coalesce(sum(rows_invalid), 0) FROM stream.sink_batches) AS batch_invalid,
          (SELECT count(*) FROM stream.coinbase_trades_quarantine) AS quarantine_rows;"
```

## Fix

- **Source != bronze (`ingest_manifest` mismatch):** Reload the affected source partitions with `--force` so bronze
  and its manifest entry are rewritten atomically:

```bash
# Examples by domain:
python -m ledgerflow.ingest fdic --force
python -m ledgerflow.ingest treasury --force
python -m ledgerflow.ingest ecb --force
python -m ledgerflow.ingest sec --datasets companyfacts,submissions --force
```

- **Silver + quarantine != accountable (`bronze` or `staging.stg_sec__facts_curated`):** Rebuild the domain's dbt
  models and tests so silver and quarantine tables are regenerated from current bronze data:

```bash
dbt build --project-dir dbt --profiles-dir dbt --select staging.fdic+
# Use `staging.macro+`, `sec_core_concepts staging.sec+`, or `tag:stream` for other domains.
```

- Record the fresh dbt results, reconcile, and advance `published.*` views once counts match:

```bash
RUN_ID="manual-fix-$(date -u +%Y%m%dT%H%M%SZ)"
python -m ledgerflow.ops start-run --run-id "$RUN_ID" --domain fdic --trigger manual
python -m ledgerflow.ops record-dbt --run-id "$RUN_ID" --results dbt/target/run_results.json
python -m ledgerflow.ops reconcile --run-id "$RUN_ID" --domain fdic
python -m ledgerflow.ops publish --run-id "$RUN_ID" --domain fdic
python -m ledgerflow.ops finish-run --run-id "$RUN_ID" --status success
```

## Verify

1. Confirm every dataset reports `difference=0` and `ok=1` in the exporter output:

```bash
python -m ledgerflow.metrics --once | grep ledgerflow_reconciliation_
```

2. Confirm `ops.current_publications` points to the newly published snapshot:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec postgres \
  psql -U ledgerflow -d ledgerflow -c \
  "SELECT domain, table_name, snapshot_id, row_count, published_at FROM ops.current_publications;"
```

3. To rehearse detection and restoration end-to-end on a non-production stack:

```bash
python scripts/drills/missing_row.py --yes
```
