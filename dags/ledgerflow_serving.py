"""Manual rebuild and verification of the ClickHouse serving layer."""

from __future__ import annotations

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

try:
    from dags import ledgerflow_common as common
except ModuleNotFoundError:
    import ledgerflow_common as common  # type: ignore[no-redef]


def build_serving_script(command: str) -> str:
    """Bash script running one ledgerflow.serving command inside the Airflow container."""
    if command not in ("rebuild", "verify"):
        raise ValueError(f"unsupported serving command: {command!r}")
    return "\n".join(
        [
            "set -euo pipefail",
            "export PYTHONNOUSERSITE=1",
            'export CLICKHOUSE_HOST="${CLICKHOUSE_HOST:-clickhouse}"',
            f'PY_BIN="${{LEDGERFLOW_VENV_PYTHON:-{common.DEFAULT_LEDGERFLOW_PYTHON}}}"',
            f'"$PY_BIN" -m ledgerflow.serving {command}',
        ]
    )


def build_serving_dag() -> DAG:
    """Create the manual `rebuild -> verify` DAG."""
    with DAG(
        dag_id="ledgerflow_serving",
        description="Rebuild the ClickHouse serving copy from published snapshots and verify it.",
        schedule=None,
        start_date=common.START_DATE,
        catchup=False,
        max_active_runs=1,
        is_paused_upon_creation=True,
        default_args=dict(common.DEFAULT_ARGS),
        tags=["ledgerflow", "serving"],
    ) as dag:
        rebuild = BashOperator(
            task_id="rebuild",
            bash_command=build_serving_script("rebuild"),
            append_env=True,
        )
        verify = BashOperator(
            task_id="verify",
            bash_command=build_serving_script("verify"),
            append_env=True,
        )
        rebuild >> verify
    return dag


dag = build_serving_dag()
