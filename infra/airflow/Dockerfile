# Airflow 3.4.1 with isolated virtualenvs for LedgerFlow CLI commands and dbt-trino.
# Build from the repository root (do not copy .env or data):
#   docker build -f infra/airflow/Dockerfile -t ledgerflow-airflow:3.4.1-py312 .
FROM apache/airflow:3.4.1-python3.12

USER root
RUN mkdir -p \
        /opt/venvs \
        /opt/ledgerflow/reports \
        /opt/ledgerflow/data/landing \
        /opt/airflow/logs \
        /tmp/ledgerflow-runs \
    && chown -R airflow:0 /opt/venvs /opt/ledgerflow /opt/airflow/logs /tmp/ledgerflow-runs

USER airflow

COPY --chown=airflow:0 pyproject.toml /tmp/ledgerflow-build/pyproject.toml
COPY --chown=airflow:0 dbt/requirements-dbt.txt /tmp/ledgerflow-build/requirements-dbt.txt

RUN python -m venv /opt/venvs/ledgerflow \
    && python -c "\
import pathlib, tomllib; \
p = pathlib.Path('/tmp/ledgerflow-build'); \
doc = tomllib.loads((p / 'pyproject.toml').read_text(encoding='utf-8')); \
proj = doc['project']; \
opt = proj['optional-dependencies']; \
reqs = list(dict.fromkeys(list(proj.get('dependencies', [])) + [ \
    r for extra in ('ingest', 'ops', 'watch') for r in opt[extra] if not r.strip().startswith('ledgerflow[') \
])); \
(p / 'requirements-ledgerflow.txt').write_text('\n'.join(reqs) + '\n', encoding='utf-8')" \
    && /opt/venvs/ledgerflow/bin/pip install --no-cache-dir -r /tmp/ledgerflow-build/requirements-ledgerflow.txt \
    && python -m venv /opt/venvs/dbt \
    && /opt/venvs/dbt/bin/pip install --no-cache-dir -r /tmp/ledgerflow-build/requirements-dbt.txt \
    && rm -rf /tmp/ledgerflow-build
