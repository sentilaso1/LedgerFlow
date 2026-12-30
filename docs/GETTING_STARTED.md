# Getting started

For a new user on Windows or Linux. You will start the local stack, load FDIC bank data, build the models and look at
the results. Every command below exists in this repository. Times are from the author's machine (see the README),
not promises for yours.

## 1. Prerequisites

| Need | Details |
| --- | --- |
| Docker | Docker Desktop (Windows, with the WSL 2 backend) or Docker Engine with the Compose v2 plugin on Linux |
| Python | 3.12 recommended (the project needs 3.11 or newer; CI uses 3.12) |
| Git | to clone the repository |
| RAM | 16 GB on the host. The results in the README were measured on a 16 GB laptop with Docker limited to 10 GB. The `core` stack alone has container limits of 7.5 GB (Trino 4 GB, object store 2 GB, catalog 1 GB, Postgres 0.5 GB). With 8 GB given to Docker, run `core` only and stop other stacks |
| Disk | Not measured for the whole lake. Known sizes: the FDIC download is 1.41 GB over the API, and the two SEC archives are 1.43 GB and 1.59 GB (kept in `data/`, which git ignores). Add Docker images. Check your space with `docker system df` |
| Network | Outbound HTTPS to the public sources. The FDIC API limits the request rate, so the first load takes minutes |

On Windows, give Docker enough memory. With the WSL 2 backend this is `memory=` in `%UserProfile%\.wslconfig`.
Keep the repository files in LF line endings (the repository has `.gitattributes` for this), because shell scripts run
inside containers.

## 2. Get the code and install Python packages

Linux:

```bash
git clone <your repository URL> ledgerflow && cd ledgerflow
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ingest]"
```

Windows (PowerShell):

```powershell
git clone <your repository URL> ledgerflow; cd ledgerflow
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev,ingest]"
```

dbt has its own pinned environment (`dbt/requirements-dbt.txt`). Create it next to `.venv`:

```bash
python3 -m venv .venv-dbt && .venv-dbt/bin/python -m pip install -r dbt/requirements-dbt.txt     # Linux
```

```powershell
py -3.12 -m venv .venv-dbt; .venv-dbt\Scripts\python -m pip install -r dbt\requirements-dbt.txt   # Windows
```

## 3. Set up `.env`

```bash
cp .env.example .env             # Linux
```

```powershell
Copy-Item .env.example .env      # Windows
```

- `.env.example` lists every variable. `.env` is ignored by git. Never commit it.
- CI starts the `core` stack from an unchanged copy of the example, so its values are enough for a first local run.
- Change the passwords and keys before you share a machine or open any port.
- Needed later, not for the first run:
  - `SEC_CONTACT_EMAIL`: the SEC requires a contact address in the request header. Use your own.
  - `SUPERSET_SECRET_KEY`, `SUPERSET_ADMIN_PASSWORD`: for the dashboards.
  - `AIRFLOW_FERNET_KEY`, `AIRFLOW_JWT_SECRET`, `AIRFLOW_ADMIN_PASSWORD`: for Airflow.
- `TRINO_USER` defaults to `ledgerflow`. See [governance/ACCESS.md](governance/ACCESS.md) before you change it.

## 4. Start the core stack

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core up -d --wait
python scripts/smoke_lakehouse.py
```

`--wait` returns when every service is healthy. A cold start took 45 s on the author's machine. The smoke test
writes a small Iceberg table through Trino, reads it back with exact decimals, and removes it. It prints `PASS`.

Ports: Trino 8080, object store 8333 (master UI 9333), catalog 8181, Postgres 5433.

## 5. First FDIC run

```bash
python -m ledgerflow.ingest fdic
```

This loads all FDIC datasets into `bronze`, with row-count checks. It took about 17 minutes on the author's machine
(14.3 min for the financials and 3.1 min for the rest). A rerun skips partitions that did not change.

Then build the models. The macro join model needs Treasury and ECB data, so leave it out for now:

Linux:

```bash
cd dbt
../.venv-dbt/bin/dbt build --profiles-dir . --select staging.fdic+ --exclude bank_failure_features_macro
cd ..
```

Windows:

```powershell
cd dbt
..\.venv-dbt\Scripts\dbt build --profiles-dir . --select staging.fdic+ --exclude bank_failure_features_macro
cd ..
```

At the time of the first FDIC slice, `dbt build` took 71 s for 40 nodes. The project is larger now.
The selector is the one Airflow uses for the FDIC domain (`staging.fdic+`). The `--exclude` is added here and has
not been run as written.

To add the other domains:

| Domain | Command | Notes |
| --- | --- | --- |
| Treasury and macro | `python -m ledgerflow.ingest treasury` then `python -m ledgerflow.ingest ecb` | 7 min and 2.4 min. Then `dbt build --select staging.macro+` and the full FDIC select |
| SEC | `python -m ledgerflow.ingest sec --datasets companyfacts,submissions` | needs `SEC_CONTACT_EMAIL`. 3 GB download. About 23 min. Then `dbt build --select sec_core_concepts staging.sec+` (about 11 min for the full project on 16 GB) |
| Coinbase | see step 7 | continuous |

## 6. Dashboards

Superset provisions both dashboards in one go (Banking System Health and Company Financials Explorer). So the FDIC
and the SEC marts must exist first. If a table is missing, provisioning stops and the container never becomes
healthy. This is read from `infra/superset/serve.sh` and `provision.py`. It was not run from an empty lake here.

By default Superset reads the schema `published`, which only exists after an Airflow run has passed the publish gate
(step 7). To read the working tables instead, set this in `.env` before you start it:

```
BI_SCHEMA=marts
```

Start it:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile bi up -d --wait
```

Open http://localhost:8088. Log in with `SUPERSET_ADMIN_USER` (default `admin`) and `SUPERSET_ADMIN_PASSWORD`.
Check the content against Trino:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile bi exec superset python /provision/verify.py
```

## 7. Optional stacks

Run these one or two at a time. Each needs `core`.

| What | Start | Open |
| --- | --- | --- |
| Pipelines in Airflow (runs ingest, dbt, reconcile, publish) | `... --profile core --profile orchestrate up -d --wait` | http://localhost:8090 (user `AIRFLOW_ADMIN_USER`, password `AIRFLOW_ADMIN_PASSWORD`). DAGs start paused. |
| Coinbase streaming | `... --profile core --profile stream up -d --build` then `cd dbt` and `dbt build --profiles-dir . --select tag:stream` | none. Stop `spark-stream` before a full `dbt build` on an 8 GB VM |
| ClickHouse serving copy | `... --profile core --profile serve up -d --wait`, then `pip install -e ".[ops]"` and `python -m ledgerflow.serving rebuild` | http://localhost:8123 |
| Bank watchlist | `pip install -e ".[watch]"`, then `python -m ledgerflow.watch run` (needs a published FDIC run) | `reports/watch/*.html` |
| Monitoring | `... --profile core --profile observe up -d --wait` | Grafana http://localhost:3000, Prometheus http://localhost:9090 |

`...` stands for `docker compose --env-file .env -f infra/docker-compose.yml`.
The ClickHouse rebuild reads the publications recorded by Airflow runs, so run at least one pipeline first.
Do not run `orchestrate` together with `stream` on a small Docker VM.

Data science notebook (needs the FDIC models):

```bash
pip install -e ".[ds]"
jupyter nbconvert --to notebook --execute --inplace notebooks/01_bank_failure_baseline.ipynb
```

Datasheets for the data science tables are in [ds/README.md](ds/README.md).

## 8. Run the tests

No stack is needed for these:

```bash
python -m ruff check .
python -m pytest -m "not integration"
python -m ledgerflow.contracts --check
python scripts/verify_roles.py --offline
```

`make lint`, `make test` and `make check` run the same checks, but `make` needs a POSIX shell (`bash`), so on Windows
use the commands above or run `make` inside WSL.

More tests:

- dbt: `dbt parse --project-dir dbt --profiles-dir dbt` (no warehouse needed), and the `dbt build` above.
- Integration tests against real Postgres and Redpanda containers:
  `pip install -e ".[dev,ingest,ops,integration]"` then `python -m pytest -q -m integration tests/integration`.
- Failure drills against a running stack: `python scripts/drills/<name>.py --yes` with `<name>` one of `missing_row`,
  `sink_crash`, `poison_message`, `catalog_down`. They change data on purpose and put it back. Read the script first.

## 9. Stop and clean up

Stop and keep the data:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile bi --profile stream --profile orchestrate --profile serve --profile observe down
```

Delete everything, including the lake, the Postgres data and the Airflow logs:

```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile bi --profile stream --profile orchestrate --profile serve --profile observe down -v
```

After `down -v` you must ingest again. Downloaded source files are in `data/` and the stream state is in
`data/stream/`. They are not Docker volumes, so delete those folders by hand if you want them gone.
Remove `.venv` and `.venv-dbt` to drop the Python environments.

## Where to go next

- [ARCHITECTURE.md](ARCHITECTURE.md): the whole flow, profiles and memory limits.
- [governance/ACCESS.md](governance/ACCESS.md): roles in Trino and ClickHouse.
- [runbooks/](runbooks/): what to do when an alert fires.
