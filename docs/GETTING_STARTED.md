# Getting started

For a new user on Windows or Linux. Steps 1 to 5 take you from nothing to this quarter's bank watchlist. Everything after that is
optional.

The Linux commands of steps 2 to 5 and 7 are run word for word on an empty Ubuntu machine by the
[fresh-install](../.github/workflows/fresh-install.yml) workflow. The Windows commands do the same but are not tested that way.

## 1. Prerequisites

| Need | Details |
| --- | --- |
| Docker | Docker Desktop (Windows, with the WSL 2 backend) or Docker Engine with the Compose v2 plugin on Linux |
| Python | 3.12 recommended (the project needs 3.11 or newer; CI uses 3.12). On Debian or Ubuntu also `sudo apt install python3-venv` |
| Git | to clone the repository |
| RAM | 16 GB on the host. The results in the README were measured on a 16 GB laptop with Docker limited to 10 GB. The `core` stack alone has container limits of 7.5 GB (Trino 4 GB, object store 2 GB, catalog 1 GB, Postgres 0.5 GB). With 8 GB given to Docker, run `core` only and stop other stacks |
| Disk | Not measured for the whole lake. Known sizes: the FDIC download is 1.41 GB over the API, and the two SEC archives are 1.43 GB and 1.59 GB (kept in `data/`, which git ignores). Add Docker images. Check your space with `docker system df` |
| Network | Outbound HTTPS to the public sources. The FDIC API limits the request rate, so the first load takes minutes |

On Windows, give Docker enough memory. With the WSL 2 backend this is `memory=` in `%UserProfile%\.wslconfig`.
Keep the repository files in LF line endings (the repository has `.gitattributes` for this), because shell scripts run
inside containers.

## 2. Get the code and install Python packages

dbt needs its own environment, `.venv-dbt`, next to the main one.

Linux:

<!-- fresh-install -->
```bash
git clone https://github.com/sentilaso1/LedgerFlow ledgerflow && cd ledgerflow
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ingest,watch]"
python3 -m venv .venv-dbt && .venv-dbt/bin/python -m pip install -r dbt/requirements-dbt.txt
```

Windows (PowerShell):

```powershell
git clone https://github.com/sentilaso1/LedgerFlow ledgerflow; cd ledgerflow
py -3.12 -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev,ingest,watch]"
py -3.12 -m venv .venv-dbt; .venv-dbt\Scripts\python -m pip install -r dbt\requirements-dbt.txt
```

If you open a new terminal later, go to the folder and activate `.venv` again.

## 3. Set up `.env`

<!-- fresh-install -->
```bash
cp .env.example .env             # Linux
```

```powershell
Copy-Item .env.example .env      # Windows
```

- `.env.example` lists every variable. `.env` is ignored by git. Never commit it.
- The example values are enough for steps 4 and 5.
- Change the passwords and keys before you share a machine or open any port.
- Needed later, not for the first run:
  - `SEC_CONTACT_EMAIL`: the SEC requires a contact address in the request header. Use your own.
  - `SUPERSET_SECRET_KEY`, `SUPERSET_ADMIN_PASSWORD`: for the dashboards.
  - `AIRFLOW_FERNET_KEY`, `AIRFLOW_JWT_SECRET`, `AIRFLOW_ADMIN_PASSWORD`: for Airflow.
- `TRINO_USER` defaults to `ledgerflow`. See [governance/ACCESS.md](governance/ACCESS.md) before you change it.

## 4. Start the core stack

<!-- fresh-install -->
```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core up -d --wait
python scripts/smoke_lakehouse.py
```

`--wait` returns when every service is healthy. A cold start took 45 s on the author's machine. The smoke test
writes a small Iceberg table through Trino, reads it back with exact decimals, and removes it. It prints `PASS`.

Ports: Trino 8080, object store 8333 (master UI 9333), catalog 8181, Postgres 5433.

## 5. Get the bank watchlist

<!-- fresh-install -->
```bash
python -m ledgerflow.quickstart
```

One command for Linux and Windows. It loads every FDIC bank report since 1984, builds and tests the models, compares the row counts with the source,
publishes the tables only if every check passed, scores all banks and writes the list. The last line tells you which file to open:

- `reports/watch/watchlist_<date>.html`: the banks to look at first, how far to trust the list, and what it cannot see.
- `reports/watch/all_banks_<date>.csv`: the same figures for every bank.

TIMING_PLACEHOLDER

If a step fails, the message names it. Run the same command again: data that is already loaded is not downloaded twice.
These files name operating banks. Keep them to yourself: the list is a screening aid, not a verdict on any bank.

## 6. More data

The same steps by hand, for one part at a time:

| Step | Command |
| --- | --- |
| Load | `python -m ledgerflow.ingest fdic` |
| Build and test (in `dbt/`; on Windows `..\.venv-dbt\Scripts\dbt`) | `../.venv-dbt/bin/dbt build --profiles-dir . --select staging.fdic+ --exclude bank_failure_features_macro+` |

The `--exclude` leaves out the one table that also needs Treasury and ECB data.

To add the other domains:

| Domain | Command | Notes |
| --- | --- | --- |
| Treasury and macro | `python -m ledgerflow.ingest treasury` then `python -m ledgerflow.ingest ecb` | 7 min and 2.4 min. Then `dbt build --select staging.macro+` and the full FDIC select |
| SEC | `python -m ledgerflow.ingest sec --datasets companyfacts,submissions` | needs `SEC_CONTACT_EMAIL`. 3 GB download. About 23 min. Then `dbt build --select sec_core_concepts staging.sec+` (about 11 min for the full project on 16 GB) |
| Coinbase | see step 8 | continuous |

## 7. Dashboards

Superset shows the published tables. After step 5 you get Banking System Health. Company Financials Explorer is added once the
SEC tables are published as well (Airflow DAG `ledgerflow_sec`, step 8); restart the `superset` service then.

<!-- fresh-install -->
```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile bi up -d --wait
```

Open http://localhost:8088. Log in with `SUPERSET_ADMIN_USER` (default `admin`) and `SUPERSET_ADMIN_PASSWORD`.
Check the content against Trino:

<!-- fresh-install -->
```bash
docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile bi exec -T superset python /provision/verify.py
```

## 8. Optional stacks

Run these one or two at a time. Each needs `core`.

| What | Start | Open |
| --- | --- | --- |
| Pipelines in Airflow (runs ingest, dbt, reconcile, publish) | `... --profile core --profile orchestrate up -d --wait` | http://localhost:8090 (user `AIRFLOW_ADMIN_USER`, password `AIRFLOW_ADMIN_PASSWORD`). See below. |
| Coinbase streaming | `... --profile core --profile stream up -d --build` then `cd dbt` and `dbt build --profiles-dir . --select tag:stream` | none. Stop `spark-stream` before a full `dbt build` on an 8 GB VM |
| ClickHouse serving copy | `... --profile core --profile serve up -d --wait`, then `pip install -e ".[ops]"` and `python -m ledgerflow.serving rebuild` | http://localhost:8123 |
| Bank watchlist again, without loading data | `python -m ledgerflow.watch run` (needs a published FDIC run: step 5 or Airflow) | `reports/watch/*.html` |
| Monitoring | `... --profile core --profile observe up -d --wait` | Grafana http://localhost:3000, Prometheus http://localhost:9090 |

`...` stands for `docker compose --env-file .env -f infra/docker-compose.yml`.
The ClickHouse rebuild reads the recorded publications, so run step 5 or at least one pipeline first.

In Airflow every DAG starts paused. Switch on `ledgerflow_fdic` first: it starts its first run at once and then runs weekly.
`ledgerflow_macro` is next. The table that joins banks with macro data waits until both have run. `ledgerflow_watch` has no
schedule: trigger it by hand after a bank run. `ledgerflow_sec` needs `SEC_CONTACT_EMAIL` and is the longest.

Do not run `orchestrate` together with `stream` on a small Docker VM.

Data science notebook (needs the FDIC models):

```bash
pip install -e ".[ds]"
jupyter nbconvert --to notebook --execute --inplace notebooks/01_bank_failure_baseline.ipynb
```

Datasheets for the data science tables are in [ds/README.md](ds/README.md).

## 9. Run the tests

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

## 10. Stop and clean up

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
