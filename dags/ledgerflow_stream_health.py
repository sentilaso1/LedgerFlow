"""Streaming freshness SLA DAG running every 30 minutes against crypto trades."""

from __future__ import annotations

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

try:
    from dags import ledgerflow_common as common
except ModuleNotFoundError:
    import ledgerflow_common as common  # type: ignore[no-redef]


def build_stream_health_dag() -> DAG:
    """Create the 30-minute strict SLA probe DAG for streaming crypto ingestion."""
    with DAG(
        dag_id="ledgerflow_stream_health",
        description="Strict freshness SLA check every 30 minutes for streaming crypto trades.",
        schedule="*/30 * * * *",
        start_date=common.START_DATE,
        catchup=False,
        max_active_runs=1,
        is_paused_upon_creation=True,
        default_args=dict(common.DEFAULT_ARGS),
        tags=["ledgerflow", "crypto", "sla"],
    ) as dag:
        BashOperator(
            task_id="check_stream_sla",
            bash_command=common.build_stream_health_script(),
            env=common.base_task_env("stream_health"),
            append_env=True,
        )
    return dag


dag = build_stream_health_dag()
