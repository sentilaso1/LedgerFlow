# Runbook: Pipeline Run Failed

Alert: `LedgerFlowRunFailed` (`severity: critical`)

## Symptom

- Prometheus fires `LedgerFlowRunFailed` because `ledgerflow_pipeline_last_run_status{status="failed"} == 1`
  for a domain (`fdic`, `macro`, `sec`, or `crypto`).
- Downstream `published.*` views were not updated for that run, and `reports/runs/<run_id>.md` records the failing
  step (`ingest`, `dbt_build`, `record_dbt`, `reconcile`, `publish`, or `sla --strict`).

## Check

1. Query `ops.pipeline_runs` for the latest failure and error summary:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec postgres \
  psql -U ledgerflow -d ledgerflow -c \
  "SELECT run_id, domain, trigger, status, started_at, finished_at, error
   FROM ops.pipeline_runs
   ORDER BY started_at DESC
   LIMIT 10;"
```

2. Check non-passing dbt nodes recorded for that `run_id` in `ops.dq_results`:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec postgres \
  psql -U ledgerflow -d ledgerflow -c \
  "SELECT run_id, node, resource_type, status, failures, message
   FROM ops.dq_results
   WHERE status NOT IN ('pass', 'success')
   ORDER BY run_id DESC, node
   LIMIT 25;"
```

3. Read the generated Markdown run report under `reports/runs/<run_id>.md` (or generate one on demand):

```bash
python -m ledgerflow.ops report --run-id "<run_id>" --out reports/runs
```

4. Check whether another crashed batch run is holding the batch writer slot (runs under 12 hours old block
   concurrent batch domains):

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec postgres \
  psql -U ledgerflow -d ledgerflow -c \
  "SELECT run_id, domain, started_at FROM ops.pipeline_runs WHERE status = 'running';"
```

## Fix

- **Stuck `running` row from a killed worker:** Mark the abandoned run failed so the batch writer slot is released:

```bash
python -m ledgerflow.ops finish-run --run-id "<stuck_run_id>" --status failed --error "worker terminated"
```

- **Trino memory pressure during full `dbt build` while streaming is active:** Stop `spark-stream` during a full
  SEC/FDIC rebuild on constrained hosts, then start `spark-stream` again afterward:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream stop spark-stream
dbt build --project-dir dbt --profiles-dir dbt --select staging.fdic+
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile stream start spark-stream
```

- **Transient upstream API error or dbt failure:** Fix the underlying cause, then trigger a fresh domain run
  through Airflow (`ledgerflow_<domain>`) or run the CLI write-audit-publish sequence:

```bash
RUN_ID="recovery-$(date -u +%Y%m%dT%H%M%SZ)"
python -m ledgerflow.ops start-run --run-id "$RUN_ID" --domain macro --trigger manual
python -m ledgerflow.ingest treasury
python -m ledgerflow.ingest ecb
dbt build --project-dir dbt --profiles-dir dbt --select staging.macro+
python -m ledgerflow.ops record-dbt --run-id "$RUN_ID" --results dbt/target/run_results.json
python -m ledgerflow.ops reconcile --run-id "$RUN_ID" --domain macro
python -m ledgerflow.ops publish --run-id "$RUN_ID" --domain macro
python -m ledgerflow.ops sla --run-id "$RUN_ID" --domain macro
python -m ledgerflow.ops finish-run --run-id "$RUN_ID" --status success
```

## Verify

1. Confirm `ledgerflow_pipeline_last_run_status{domain="<domain>",status="success"}` is `1.0` and
   `ledgerflow_dbt_last_run_failures{domain="<domain>"}` is `0.0`:

```bash
python -m ledgerflow.metrics --once | grep -E "ledgerflow_(pipeline_last_run|dbt_last_run)"
```

2. Confirm `LedgerFlowRunFailed` clears in Prometheus (`http://127.0.0.1:9090/alerts`).
