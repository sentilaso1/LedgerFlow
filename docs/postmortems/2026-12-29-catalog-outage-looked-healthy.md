# A catalog outage looked like missing tables

Date: 2026-12-29. Found by: the `catalog_down` drill. Impact: none on users; monitoring only.

**What happened.** The drill stopped the Iceberg catalog and expected the exporter to report Trino as down. After 20 s it still
reported `ledgerflow_exporter_up{source="trino"} 1`, and the next drill was told that the stream tables did not exist.

**Cause.** The table check reads `information_schema.tables`. With the catalog unreachable, Trino 476 returned no rows
there instead of an error, so an outage and a missing table gave the same answer. No alert would have fired.

**Fix.** When a table is not found, `TrinoWarehouse.table_exists` now also lists the schemas, which does raise during an outage.
A unit test covers both cases. The repeated drill passes: Trino is reported down, Postgres metrics are still served, and all
21 publications are intact.

**Lesson.** "Not found" is only an answer when the source is known to be up. Alerts need a drill that breaks the real
dependency; the unit tests with fakes had passed.
