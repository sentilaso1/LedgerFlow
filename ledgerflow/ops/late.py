"""Airflow deadline callback: record a pipeline run that is still going after its time limit."""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any


def report_late_run(domain: str, limit_minutes: int, context: dict[str, Any]) -> None:
    """Called by Airflow when a run passes its deadline.

    Airflow's own environment has no Postgres driver of this project, so the work is done by the project CLI.
    """
    run = context["dag_run"]
    python = os.environ.get("LEDGERFLOW_VENV_PYTHON", "/opt/venvs/ledgerflow/bin/python")
    if not os.path.exists(python):
        python = sys.executable
    subprocess.run(
        [
            python, "-m", "ledgerflow.ops", "record-late",
            "--run-id", str(run["dag_run_id"]),
            "--domain", domain,
            "--limit-minutes", str(limit_minutes),
        ],
        check=True,
        timeout=60,
    )
