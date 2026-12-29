# 0004. Write, audit, publish with snapshot-pinned views

Status: Accepted

## Context

dbt overwrites the gold tables in place. If a load is short or a test fails, the damaged numbers are already in the
tables that dashboards read, and an alert only tells users that they have been looking at wrong data.

## Decision

- Consumers read views in the Iceberg schema `published`. Each view is `SELECT * FROM <gold table> FOR VERSION AS OF
  <snapshot id>`, so it does not change when the table behind it is rebuilt.
- Every pipeline run is `ingest -> dbt build -> record results -> reconcile -> publish -> SLA -> report`. `publish` moves the
  views only when no dbt node failed or was skipped and every row count reconciles. It resolves all snapshots first, and
  if one view fails its check the views already moved go back to their previous snapshot.
- Gold models use `on_table_exists: replace`, which keeps the snapshot history of a table across rebuilds. The default
  (`rename`) creates a new table and loses it.
- Gold tables can depend on two domains (`ds.bank_failure_features_macro`). Only one batch domain is rebuilt at a time, and such a
  table is held on its old snapshot while the other domain's last run is a failure.
- Runs, reconciliations, test results, SLA checks and publications are rows in the Postgres schema `ops`. A missed
  freshness SLA is recorded but does not block publishing: late data must not hide correct data.
- Maintenance compacts a table and expires old snapshots only when the published snapshot is the current one, because
  expiring could otherwise delete the snapshot that users read.

## Alternatives

- Iceberg branches (write to a branch, then fast-forward) are the closest fit, but the table materialization of dbt-trino 1.10 has no
  setting to write to one.
- A second copy of every gold table doubles the storage and the copy step can fail halfway.
- Airflow's own deadline alerts notify, but do not leave a queryable history of what was on time.

## Consequences

- A failed run is invisible to users: they keep the last good numbers, with their date.
- Superseded snapshots take space until maintenance runs.
- Tools that read Iceberg files directly cannot see Trino views. They must take the snapshot id from
  `ops.current_publications`.
