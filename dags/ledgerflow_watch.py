"""Manual walk-forward scoring, report generation, and freshness check for the bank watchlist."""

from __future__ import annotations

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG

try:
    from dags import ledgerflow_common as common
except ModuleNotFoundError:
    import ledgerflow_common as common  # type: ignore[no-redef]

WATCH_OUT_DIR = "/opt/ledgerflow/reports/watch"
WATCH_PUBLIC_DIR = "/opt/ledgerflow/reports/watch/public"


def build_watch_script(command: str) -> str:
    """Bash script running one `ledgerflow.watch` command inside the Airflow container."""
    if command == "run":
        watch_cmd = (
            f'"$PY_BIN" -m ledgerflow.watch run '
            f"--out-dir {WATCH_OUT_DIR} --public-dir {WATCH_PUBLIC_DIR}"
        )
    elif command == "check":
        watch_cmd = '"$PY_BIN" -m ledgerflow.watch check'
    else:
        raise ValueError(f"unsupported watch command: {command!r}")
    return "\n".join(
        [
            "set -euo pipefail",
            "export PYTHONNOUSERSITE=1",
            f'PY_BIN="${{LEDGERFLOW_VENV_PYTHON:-{common.DEFAULT_LEDGERFLOW_PYTHON}}}"',
            watch_cmd,
        ]
    )


def build_watch_dag() -> DAG:
    """Create the manual `run -> check` bank watchlist DAG."""
    with DAG(
        dag_id="ledgerflow_watch",
        description="Score the bank watchlist from published snapshots and verify freshness.",
        schedule=None,
        start_date=common.START_DATE,
        catchup=False,
        max_active_runs=1,
        is_paused_upon_creation=True,
        default_args=dict(common.DEFAULT_ARGS),
        tags=["ledgerflow", "watch"],
    ) as dag:
        run_task = BashOperator(
            task_id="run",
            bash_command=build_watch_script("run"),
            append_env=True,
        )
        check_task = BashOperator(
            task_id="check",
            bash_command=build_watch_script("check"),
            append_env=True,
        )
        run_task >> check_task
    return dag


dag = build_watch_dag()
