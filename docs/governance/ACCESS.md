# Access roles

Who may read or write which data, in Trino and in ClickHouse, and how to change it.

> [!WARNING]
> The local Trino has no password authentication. Trino takes the user name from the client as given.
> Anyone who can reach port 8080 can type `analyst` or `engineer` as the user name.
> The roles below show **authorization**: what each name may do once Trino believes the name.
> They do not prove who someone is. For real identities Trino needs TLS and an authenticator
> (password file, LDAP, OAuth2 or similar). That is not set up here.

The roles also do not protect the files. The object store (S3 port 8333), the Iceberg catalog (port 8181),
Postgres (port 5433) and ClickHouse read or hold the same data without going through Trino.
Whoever has the keys from `.env` can read everything.

## Roles in Trino

The rules are in [infra/trino/etc/rules.json](../../infra/trino/etc/rules.json). The switch is
[infra/trino/etc/access-control.properties](../../infra/trino/etc/access-control.properties).
Trino 476, file-based system access control, rules reloaded every 30 seconds (`security.refresh-period`).

| User name | Purpose | Rights |
| --- | --- | --- |
| `engineer` | people who run and change the platform | everything |
| `ledgerflow` | pipeline user (`TRINO_USER`, default `ledgerflow`): dbt, Airflow, publish, exporter, Superset | everything |
| `data_scientist` | feature work and models | `SELECT` on schemas `ds`, `published`, `marts`, `silver`. No writes |
| `analyst` | BI and ad hoc questions | `SELECT` on schema `published` only. No writes |
| any other name | unknown | no data. Can only run metadata queries that list what it may see (nothing) |

If you change `TRINO_USER` in `.env`, change the user pattern `(engineer|ledgerflow)` in `rules.json` too.
Rules are plain text and cannot read environment variables.

### Role by schema (Trino, catalog `iceberg`)

`R` = read (`SELECT`). `W` = write and DDL. `-` = no access.

| Schema | Content | engineer | ledgerflow | data_scientist | analyst | other |
| --- | --- | :-: | :-: | :-: | :-: | :-: |
| `bronze` | raw landed data | R W | R W | - | - | - |
| `staging` | dbt staging views | R W | R W | - | - | - |
| `silver` | checked data | R W | R W | R | - | - |
| `quarantine` | rejected rows with reasons | R W | R W | - | - | - |
| `marts` | star schema, aggregates | R W | R W | R | - | - |
| `ds` | data science tables | R W | R W | R | - | - |
| `stream` | Coinbase sink tables | R W | R W | - | - | - |
| `published` | views pinned to the last good snapshots | R W | R W | R | R | - |
| `information_schema` | metadata, filtered to what the user may see | R | R | R | R | R (empty) |
| `system.jdbc` | JDBC metadata | R | R | R | R | R |
| `system.runtime` | running queries | R | R | - | - | - |

"Metadata, filtered" means a user sees only the schemas and tables they may read.
The analyst sees `published` and nothing else. An unknown name sees nothing.

The catalog rule gives every user `read-only` on `iceberg` and `system`. Only `engineer` and `ledgerflow` get `all`.
So a write is refused twice: at catalog level and by the missing table privilege.

New schemas are closed by default. Everyone except `engineer` and `ledgerflow` needs a new rule first.

## Views in `published` work for analysts

[ledgerflow/ops/publish.py](../../ledgerflow/ops/publish.py) builds each view through `published_view_sql` in
[ledgerflow/ops/warehouse.py](../../ledgerflow/ops/warehouse.py):

```sql
CREATE OR REPLACE VIEW iceberg.published.<table> AS
SELECT * FROM iceberg.<marts|ds>.<table> FOR VERSION AS OF <snapshot id>
```

There is no `SECURITY` clause, so the view gets Trino's default, `SECURITY DEFINER`.
The definer is the user who ran the statement. In the pipeline that is `ledgerflow`.
When an analyst reads a view, Trino checks `SELECT` on the view for the analyst
and `SELECT` on the table behind it for the definer. The analyst needs no right on `marts` or `ds`.

What follows:

1. **Analysts can read the content of every published view, and only through the view.**
   Direct reads of `marts`, `ds`, `silver` and so on are denied. `scripts/verify_roles.py` checks this pair.
2. **`published` covers gold tables from `ds` as well as `marts`.**
   An analyst therefore reads `ds` content (for example the bank-failure features) through its view.
   There are no column or row filters. If a table must be hidden from analysts, do not publish it, or publish
   a narrower view.
3. **A view is only as strong as its definer.** If `ledgerflow` loses `SELECT` on a table, every analyst query
   on its view fails with access denied. If someone replaces a view while connected as another user,
   that user becomes the definer.
   Run publish only as the pipeline user.
4. **`ledgerflow` must be able to create a view over tables it does not own.**
   For that, Trino's file-based rules need `GRANT_SELECT` on the base tables (the creator must be allowed to
   pass `SELECT` on). `rules.json` gives `ledgerflow` that privilege everywhere. Removing it breaks publishing.
5. **Analysts cannot change or replace a view.** They have no create or ownership rights. They cannot reach the
   Iceberg hidden tables (`"t$snapshots"`) because those belong to the schemas they cannot read.
   They see only the snapshot the view is pinned to.

> [!NOTE]
> Points 3 and 4 follow from how Trino documents file-based rules and view security. They were not tested on a
> running Trino in this change. Run `python scripts/verify_roles.py` and one publish after enabling the rules.

## Enable it

The `trino` service in [infra/docker-compose.yml](../../infra/docker-compose.yml) mounts the rules:

```yaml
      - ./trino/etc/access-control.properties:/etc/trino/access-control.properties:ro
      - ./trino/etc:/etc/trino/access:ro
```

After changing the mounts, recreate the container and check:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core up -d trino
python scripts/verify_roles.py
```

The folder is mounted instead of the single file so that an edit with an editor that replaces the file is still seen.
If the JSON is invalid, Trino does not start. Check the rules before you restart:

```bash
python scripts/verify_roles.py --offline    # reads rules.json, needs no Trino
python -m pytest tests/test_verify_roles.py
```

## Check it

`python scripts/verify_roles.py` connects as each role and prints one row per statement:

```
check                                   engineer  pipeline  data_scientist  analyst  other
read marts.dim_institution              allow     allow     allow           deny     deny
write create table marts.lf_verify_...  -         -         deny            deny     deny
```

- Reads run `SELECT * ... LIMIT 1` on one existing table per schema.
- Writes are `CREATE SCHEMA`, `CREATE TABLE` and `CREATE VIEW` with the scratch name `lf_verify_roles_scratch`,
  sent only to roles that must be denied. The script refuses to start if that name already exists.
  If a write is wrongly allowed, the engineer account drops the scratch object and the run reports a mismatch.
- The exit code is 1 on any mismatch, 2 if it cannot run, 0 otherwise. `--strict` also fails when a schema has no
  table to probe.
- The `--offline` mode evaluates `rules.json` with a small model of Trino's first-match-wins rules.
  It checks the file, not Trino. The live mode checks Trino.

Superset, dbt and Airflow connect as `ledgerflow`, so dashboards run with pipeline rights.
To run dashboards as `analyst`, set the user in `TRINO_URI` of the `superset` service. This is not done and
not tested.

## Roles in ClickHouse

ClickHouse is a serving copy of published data ([docs/serving/clickhouse.md](../serving/clickhouse.md)).

| User | Defined in | Rights |
| --- | --- | --- |
| `CLICKHOUSE_USER` (default `ledgerflow`) | compose environment | full, including access management (`CLICKHOUSE_DEFAULT_ACCESS_MANAGEMENT=1`). Used by `python -m ledgerflow.serving` |
| `bi` | [infra/clickhouse/users.d/bi.xml](../../infra/clickhouse/users.d/bi.xml) | `GRANT SELECT ON serving.*` only. `readonly = 1`. 30 s query limit, 600 MB memory, 2 threads. Password from `CLICKHOUSE_BI_PASSWORD` |

| Database | ledgerflow | bi |
| --- | :-: | :-: |
| `serving` (stable views) | R W | R |
| `serving_a`, `serving_b` (colour tables) | R W | - (views read them as definer) |
| `lake` (temporary, during a rebuild) | R W | - |
| `system` | R W | - |

The compose file has a development default for the `bi` password. Set your own in `.env` on any shared machine.
The port is bound to `127.0.0.1`, and `bi.xml` allows any source address, so the bind is the only network limit.
ClickHouse users are checked with a password, unlike Trino names.

## Change process

1. Open a change that edits `infra/trino/etc/rules.json` (or `bi.xml`) and this file in the same commit.
2. If you add a schema, a user or a right, update `READ_ACCESS` and the checks in `scripts/verify_roles.py`
   so the matrix states the intent first. A rule without a matrix row is not accepted.
3. Run `python scripts/verify_roles.py --offline` and `python -m pytest tests/test_verify_roles.py`.
4. An engineer reviews the diff. Look for: a new `allow: all`, a new write privilege, a wider user pattern,
   a rule above the catch-all that matches everyone.
5. After merge, wait 30 seconds (or restart Trino) and run `python scripts/verify_roles.py` on the live stack.
6. For ClickHouse, restart the container after editing `bi.xml` and run a `SELECT` and an `INSERT` as `bi`.
   The insert must fail.

## Not verified

- The live run of `scripts/verify_roles.py` has not been run against a Trino with these rules.
- The query rules (`queries` section) were written from the documentation. If a role cannot see its own queries
  in the Trino UI, change that section.
- Whether Trino hides empty schemas from users without rights is assumed. The check only fails if a user sees a
  schema outside its grant.
