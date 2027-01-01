# Architecture

LedgerFlow is a lakehouse on one machine. Data comes from public sources, lands as Apache Iceberg tables on an
S3-compatible store, is modelled with dbt on Trino, and reaches users only after a gate has checked it.

Everything below is read from [infra/docker-compose.yml](../infra/docker-compose.yml), the dbt project and the
Python package. Numbers marked "limit" are compose limits, not measurements.

## The flow

```mermaid
flowchart LR
  subgraph SRC["Public sources"]
    FDIC["FDIC API"]
    TRS["Treasury API and yield CSV"]
    ECB["ECB rates"]
    SEC["SEC bulk files"]
    CB["Coinbase WebSocket and REST"]
  end

  subgraph ING["Ingest (Python, run by hand or by Airflow)"]
    BATCH["ledgerflow.ingest: paged, idempotent, manifest with row counts"]
    PROD["coinbase-producer: idempotent, state file, REST gap backfill"]
  end

  subgraph STR["Streaming (profile stream)"]
    RP["Redpanda 9092 internal, 19092 host: topic coinbase.matches"]
    SPK["spark-stream: 30 s micro batches, MERGE, checkpoints"]
  end

  subgraph LAKE["Lakehouse (profile core)"]
    S3["SeaweedFS S3 8333, master UI 9333"]
    CAT["Iceberg REST catalog 8181"]
    TR["Trino 476 on 8080"]
    PG["Postgres 5433 on host: schema ops, Airflow and Superset metadata"]
  end

  subgraph ORCH["Airflow 3 on 8090 (profile orchestrate)"]
    DAG["ingest, dbt build, record results, reconcile, publish, SLA, report"]
  end

  subgraph USE["Serving"]
    SUP["Superset 8088 (profile bi)"]
    CH["ClickHouse 8123 (profile serve), user bi"]
    DS["Notebooks: PyIceberg and Trino"]
  end

  subgraph OBS["Observability (profile observe)"]
    EXP["exporter 9108"]
    PROM["Prometheus 9090"]
    GRAF["Grafana 3000"]
  end

  FDIC --> BATCH
  TRS --> BATCH
  ECB --> BATCH
  SEC --> BATCH
  CB --> PROD
  BATCH --> CAT
  BATCH --> S3
  PROD --> RP --> SPK --> CAT
  SPK --> S3
  CAT --- S3
  TR --> CAT
  TR --> S3
  DAG --> BATCH
  DAG -->|"dbt-trino"| TR
  DAG -->|"results, reconciliation, publications"| PG
  DAG -->|"publish views"| TR
  TR -->|"published views"| SUP
  TR --> DS
  CAT -->|"snapshots named in ops.current_publications"| CH
  PG --> CH
  PG --> EXP
  TR --> EXP
  RP --> EXP
  EXP --> PROM --> GRAF
```

## Layers

| Schema | Written by | Content |
| --- | --- | --- |
| `bronze` | ingest | Raw data as received, plus `ingest_manifest` with expected row counts per partition |
| `staging` | dbt (views) | Names and types over bronze |
| `silver` | dbt | Rows that passed the data contract |
| `quarantine` | dbt | Rows that failed a check, with the reason |
| `marts` | dbt | Facts, dimensions (SCD2 institutions, bitemporal SEC facts), aggregates |
| `ds` | dbt | Point-in-time tables for data scientists |
| `stream` | Spark sink | `coinbase_trades`, its quarantine table and `sink_batches` |
| `published` | publish step | Views over `marts` and `ds`, pinned to one Iceberg snapshot each |

Contracts for the columns live in `ledgerflow/contracts/`. The generated dictionary is
[governance/DATA_DICTIONARY.md](governance/DATA_DICTIONARY.md). Rules: money is never floating point, and invalid
rows go to quarantine with a reason.

## Write, audit, publish

[ADR 0004](adr/0004-write-audit-publish.md) has the reasoning. The code is
[ledgerflow/ops/publish.py](../ledgerflow/ops/publish.py).

1. **Write.** dbt rebuilds gold tables with `on_table_exists: replace`, which keeps the Iceberg snapshot history.
2. **Audit.** The run records every dbt node result and reconciles row counts: source = bronze = silver + quarantine.
3. **Gate.** The publish step refuses when there are no recorded results, when any dbt node failed, errored or was
   skipped, or when any reconciliation is not `ok`. It also holds a table that another domain builds too, while that
   domain's last run failed.
4. **Publish.** It finds the current snapshot of every gold table, runs
   `CREATE OR REPLACE VIEW published.<t> AS SELECT * FROM <gold> FOR VERSION AS OF <id>`, and compares the row count
   read through the view with the snapshot count. If one view fails, the views already moved go back to their
   previous snapshot. The publications are stored in `ops` in one transaction.
5. **SLA and report.** A missed freshness SLA is recorded and alerted, but does not block publishing.

Users read `published`. A failed run leaves them on the last good numbers.
See [governance/ACCESS.md](governance/ACCESS.md) for who may read what.

## Streaming path

Coinbase WebSocket matches and REST backfill, for BTC-USD and ETH-USD, go through an idempotent producer into the
topic `coinbase.matches` (2 partitions, 7 days retention). Spark Structured Streaming reads it in 30 second
micro batches and merges into `stream.coinbase_trades` on the natural key, with checkpointed offsets. Unreadable
records go to a quarantine table and, unchanged, to the dead-letter topic `coinbase.matches.dlq`. dbt (`tag:stream`) builds `marts.fct_crypto_trade`, `ds.crypto_bars_1m` and
`ds.crypto_realized_vol`. The `crypto` domain in Airflow rebuilds and publishes them.
Details: [ds/crypto_bars.md](ds/crypto_bars.md).

## Serving path

BI tools read `published` through Trino (Superset). For low-latency lookups, `python -m ledgerflow.serving rebuild`
loads a disposable ClickHouse copy from the published snapshots, compares it with Trino, and then switches the
`serving.*` views. The read-only user `bi` sees only `serving`.
Details: [serving/clickhouse.md](serving/clickhouse.md), [ADR 0005](adr/0005-clickhouse-serving-layer.md).

## Decision path

`python -m ledgerflow.watch run` (DAG `ledgerflow_watch`) reads the published snapshots of the bank features, solvency
and failures, scores every quarter since 2001 with models that only know earlier outcomes, and writes
`ds.bank_watch_scores`, a private watchlist and a public backtest. `check` fails when the scores are older than the published data.
Details: [ds/bank_watch.md](ds/bank_watch.md), [ADR 0006](adr/0006-bank-watchlist-two-checks.md).

## Observability

The exporter turns the Postgres `ops` tables, Trino reachability, Iceberg `stream.*` state and the Redpanda topic
into Prometheus metrics. Prometheus keeps 3 days and evaluates eight alert rules
(reconciliation mismatch, run failed, run late, SLA missed, publication stale, consumer lag, sink stalled, exporter source
down). Each rule names a runbook in [runbooks/](runbooks/). Grafana shows the alert timeline first, then
reconciliation, freshness and published age. Rules have their own tests in CI (`promtool test rules`).

## What runs in which compose profile

Start with `docker compose --env-file .env -f infra/docker-compose.yml --profile <name> ... up -d`.
Profiles `bi`, `stream`, `orchestrate`, `serve` need `core`. `observe` has no `depends_on` but its exporter reads
Postgres and Trino, so run it with `core`.

| Profile | Services | Host ports |
| --- | --- | --- |
| `core` | `objectstore`, `objectstore-init` (one-shot), `iceberg-rest`, `trino`, `postgres` | 8333, 9333, 8181, 8080, 5433 |
| `bi` | `superset-db-init` and `superset-init` (one-shot), `superset` | 8088 |
| `stream` | `redpanda`, `redpanda-init` (one-shot), `coinbase-producer`, `spark-stream` | 19092 |
| `orchestrate` | `airflow-init` (one-shot), `airflow-apiserver`, `airflow-scheduler`, `airflow-dag-processor` | 8090 |
| `serve` | `clickhouse` | 127.0.0.1:8123 |
| `observe` | `exporter`, `prometheus`, `grafana` | 127.0.0.1:9108, 9090, 3000 |

The compose file says not to run `orchestrate` together with `stream` in a small Docker VM.

## Memory limits (from the compose file)

These are `mem_limit` values, the most a container may use. Real use is lower. Measured so far: the core stack used
about 1.5 GB when it was first started (PLAN.md, phase 0), Superset about 300 MiB, the producer 50 MiB during a
long backfill.

| Service | Limit | Note |
| --- | ---: | --- |
| `objectstore` | 2048 MiB | raised after an out-of-memory kill during parallel writes |
| `iceberg-rest` | 1024 MiB | JVM heap 512 MB |
| `trino` | 4096 MiB | JVM heap 3 GB, per-query limit 1400 MB |
| `postgres` | 512 MiB | |
| `objectstore-init` | 256 MiB | one-shot |
| `superset` | 1536 MiB | |
| `superset-init` | 1536 MiB | one-shot |
| `superset-db-init` | 128 MiB | one-shot |
| `redpanda` | 1536 MiB | |
| `coinbase-producer` | 256 MiB | |
| `spark-stream` | 2048 MiB | |
| `redpanda-init` | 256 MiB | one-shot |
| `airflow-apiserver` | 900 MiB | |
| `airflow-scheduler` | 2048 MiB | |
| `airflow-dag-processor` | 600 MiB | |
| `airflow-init` | 600 MiB | one-shot |
| `clickhouse` | 2048 MiB | |
| `exporter` | 128 MiB | |
| `prometheus` | 256 MiB | |
| `grafana` | 256 MiB | |

Sum of the limits of the long-running services per profile:

| Profile | Sum of limits |
| --- | ---: |
| `core` | 7,680 MiB |
| `bi` | 1,536 MiB |
| `stream` | 3,840 MiB |
| `orchestrate` | 3,548 MiB |
| `serve` | 2,048 MiB |
| `observe` | 640 MiB |

`core` plus `stream` plus `bi` adds up to more than 10 GB of limits, so the README's "Docker limited to 10 GB"
works only because real use stays below the limits. Heavy jobs take turns.

## Known limits

- **One machine, one node each.** Trino, Redpanda (dev-container mode, one core), Spark (local) and SeaweedFS are
  single nodes. There is no high availability and no backup of the Docker volumes. `down -v` deletes the lake.
- **No authentication on Trino.** Roles are authorization only
  ([governance/ACCESS.md](governance/ACCESS.md)). The catalog, S3 and Postgres ports are open on the host.
- **Test-grade catalog.** The Iceberg REST catalog is the `iceberg-rest-fixture` image with a SQLite file and one
  pooled connection, so concurrent commits queue (see the comments in the compose file). It is a test-grade
  component, not a production catalog.
- **Airflow:** `LocalExecutor`, one task at a time (a pool of 1). A second slot is free for the deadline report of a late run. DAGs are created paused. Domains take turns.
- **Memory.** The SEC load runs as 20 CIK slices to stay inside Trino's memory. On an 8 GB Docker VM, stop
  `spark-stream` before a full `dbt build`.
- **ClickHouse is a copy,** rebuilt in full, not incrementally. A full scan of trades is faster in Trino
  (707 ms against 1,116 ms in the measured benchmark).
- **Streaming latency** was p50 18.8 s and p95 33.0 s with 30 second micro batches. It is not real time.
- **Two products only:** BTC-USD and ETH-USD.
- **FDIC numbers are the restated ones,** not the first filing ([ds/bank_failure_features.md](ds/bank_failure_features.md)).
- **dbt docs site has no warehouse column types** because CI cannot reach a warehouse.
- **AWS** (S3, Glue, Athena) ran once, was checked and was removed ([how](../infra/aws/README.md)). Nothing runs there now.
