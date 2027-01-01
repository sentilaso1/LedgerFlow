# Runbook: Pipeline Run Late

Alert: `LedgerFlowRunLate` (`severity: warning`)

## Symptom

- A run of `ledgerflow_<domain>` is still going after its time limit, counted from the moment Airflow queued it:
  `fdic` 60, `macro` 45, `sec` 120, `crypto` 30 minutes.
- Airflow's deadline alert called `ledgerflow.ops record-late`, which wrote the run to `ops.late_runs`.
- The alert clears when a run of that domain finishes. If that run failed, `LedgerFlowRunFailed` takes over.

Nothing is stopped: users keep reading the last published snapshot.

## Check

1. Which run is late, and since when:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core exec postgres \
  psql -U ledgerflow -d ledgerflow -c \
  "SELECT domain, airflow_run_id, limit_minutes, recorded_at
   FROM ops.late_runs ORDER BY recorded_at DESC LIMIT 5;"
```

2. Which step it is in: open the run in Airflow (http://localhost:8090) and read the log of the running task.
   `start_run` waiting for a retry means that another domain is still rebuilding shared tables.

## Fix

- **Waiting in `start_run`:** let the other domain finish. If that run crashed without closing, mark it failed with
  `python -m ledgerflow.ops finish-run --run-id "<run_id>" --status failed --error "crashed"`.
- **Slow `ingest`:** the source is slow or limits requests. Let it continue; loaded partitions are kept.
- **Slow or hung `dbt_build`:** check Trino's memory and running queries. If it is stuck, mark the task failed in Airflow,
  then trigger the DAG again. Publishing is refused for the failed run, so no half-built table reaches users.
- **Nothing is wrong, the data has grown:** raise the limit in `RUN_LIMIT_MINUTES` (`dags/ledgerflow_domains.py`).

## Limits

- Deadline alerts are marked experimental by Airflow. Freshness (`ops.sla_results`) stays the measure that counts.
- Airflow must be running: a laptop that is switched off reports nothing.
