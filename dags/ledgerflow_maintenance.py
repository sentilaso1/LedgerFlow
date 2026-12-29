"""Weekly Iceberg compaction and snapshot expiration DAG."""

from __future__ import annotations

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, Param

try:
    from dags import ledgerflow_common as common
except ModuleNotFoundError:
    import ledgerflow_common as common  # type: ignore[no-redef]


def build_maintenance_dag() -> DAG:
    """Create the weekly Iceberg optimize and snapshot expiration DAG."""
    with DAG(
        dag_id="ledgerflow_maintenance",
        description="Weekly Iceberg table optimization and snapshot expiration.",
        schedule="0 3 * * 0",
        start_date=common.START_DATE,
        catchup=False,
        max_active_runs=1,
        is_paused_upon_creation=True,
        default_args=dict(common.DEFAULT_ARGS),
        params={
            "retention_days": Param(
                7,
                type="integer",
                minimum=1,
                maximum=365,
                description="Snapshot retention threshold in days.",
            ),
        },
        tags=["ledgerflow", "maintenance"],
    ) as dag:
        BashOperator(
            task_id="compact_and_expire",
            bash_command=common.build_maintenance_script(),
            env={"LF_RETENTION_DAYS": "{{ params.retention_days }}"},
            append_env=True,
        )
    return dag


dag = build_maintenance_dag()
