# Superset with the Trino, ClickHouse and Postgres drivers the stock image lacks.
# The image ships a uv-managed venv at /app/.venv without pip, so install with uv.
# sqlalchemy is pinned to the version Superset 6.1.0 ships so the driver cannot upgrade it.
FROM apache/superset:6.1.0-py312
USER root
RUN uv pip install --no-cache --python /app/.venv/bin/python \
        "trino[sqlalchemy]==0.341.0" "clickhouse-connect[sqlalchemy]==1.14.0" "psycopg2-binary==2.9.13" "sqlalchemy==1.4.54"
COPY superset_config.py /app/pythonpath/superset_config.py
USER superset
