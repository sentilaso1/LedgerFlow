# 0003. FDIC ingest design and the balance sheet identity

Status: Accepted

## Context

Phase 1 loads every FDIC call report since 1984 plus institutions, structure events and failures. The data
must arrive complete (no dropped or duplicated rows) and every row must be checked against a data contract.
Facts that shaped the design, measured on the live API on 2026-12-19:

- The API moved to `https://api.fdic.gov/banks`. `limit` is capped at 10,000 rows per page.
- `sort_by=ID` returns HTTP 400. `CERT` sorts, but it is unique only inside one report date.
- `/institutions` and `/history` omit null fields, so records in one response have different key sets.
- Rapid bursts get HTTP 429 and then a 403 block that clears after about 3 minutes.
- Each response names its source snapshot (`meta.index.name`). `/history` is reindexed daily.

## Decision

- Financials are fetched one report date at a time (171 partitions), sorted by `CERT`. Each partition must
  return exactly the row count that FDIC's own server-side aggregate gives for that date. Every record ID must
  be distinct, and the snapshot name must not change between pages. Otherwise the partition is refetched
  once, then marked failed.
- Raw gzip pages are kept in the landing zone so bronze can be rebuilt without calling the API again.
- Bronze stores every source field as a string holding the exact source text (JSON parsed with
  `parse_float=str`). Columns are the union of keys across pages, so a missing key becomes NULL.
- A bronze partition is replaced with an Iceberg overwrite filtered on `repdte`, which is idempotent. A
  manifest row records the expected, landed and bronze counts and the snapshot name. A rerun skips
  partitions whose snapshot and count are unchanged.
- Requests from all threads are spaced 0.5 s apart, honour `Retry-After` and use exponential backoff.
- Typing, quarantine reasons and warnings are generated from the contract into dbt macros
  (`python -m ledgerflow.contracts`), and CI fails if they drift.
- The balance sheet identity is `ASSET = LIAB + EQTOT`, not `LIAB + EQ`. `EQ` excludes noncontrolling
  interests. A gap of 10 or less (USD thousands) is rounding and passes. A larger gap is a warning:
  the row stays in silver with `dq_warnings` and `balance_gap` set. It is not quarantined.

## Consequences

- A full reload is bounded by the API rate (about 14 minutes), not by local compute.
- Savings institutions from the 1980s stay in the data, which matters for failure modelling in phase 2.
  Users must filter on `dq_warnings` when they need exact balance sheets.
- The local catalog had to change. The REST catalog image defaulted to an in-memory SQLite database, so
  tables vanished when the pool recycled a connection. It now uses a SQLite file in WAL mode with one
  pooled client, and was stress-tested with 8 concurrent writers.

## Alternatives

- Deep offset paging over the whole financials index: rejected because the order is not stable without a
  unique sort key.
- Quarantining rows that break the identity: rejected because it would remove 1,141 real filings, 1,138 of
  them from the 1984–1990 savings and loan crisis, which is the population a failure model needs.

## Evidence

- Bronze holds 1,687,023 financials rows over 171 report dates with 1,687,023 distinct IDs. Per date, the
  row count and the exact sum of `ASSET` equal FDIC's aggregate for all 171 dates.
- `ASSET` against `LIAB + COALESCE(EQTOT, 0)`:

  | Gap (USD thousands) | Rows | Share |
  | --- | --- | --- |
  | 0 | 1,657,648 | 98.26% |
  | 1 to 10 | 28,233 | |
  | Over 10 | 1,141 | 0.068% (1,138 of them in 1984–1990) |

- With `LIAB + EQ` instead, 107 of the 4,623 rows for 2024-03-31 fail. The other 17 rows of that date are US
  branches of foreign banks, which report no equity and have `LIAB = ASSET`.
