"""DAG integrity, dependency, trigger-rule, and template safety checks."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pytest

from dags import ledgerflow_common as common

pytest.importorskip("airflow")
DagBag = pytest.importorskip("airflow.dag_processing.dagbag").DagBag
jinja2 = pytest.importorskip("jinja2")

DAGS_DIR = Path(__file__).resolve().parents[2] / "dags"
DOMAIN_NAMES = ("fdic", "macro", "sec", "crypto")
EXPECTED_DAG_IDS = {
    "ledgerflow_fdic",
    "ledgerflow_macro",
    "ledgerflow_sec",
    "ledgerflow_serving",
    "ledgerflow_watch",
    "ledgerflow_crypto",
    "ledgerflow_stream_health",
    "ledgerflow_maintenance",
}


@pytest.fixture(scope="module")
def dag_bag() -> Any:
    """Load all LedgerFlow DAGs without Airflow example DAGs."""
    return DagBag(dag_folder=str(DAGS_DIR))


def test_dagbag_has_no_import_errors(dag_bag: Any) -> None:
    """Every DAG module in dags/ parses with zero import errors."""
    assert dag_bag.import_errors == {}


def test_expected_dag_ids(dag_bag: Any) -> None:
    """The DagBag exposes the exact expected set of LedgerFlow DAGs."""
    assert set(dag_bag.dags) == EXPECTED_DAG_IDS


def test_common_dag_settings(dag_bag: Any) -> None:
    """All DAGs disable catchup, cap active runs at 1, and start paused."""
    for dag_id in EXPECTED_DAG_IDS:
        dag = dag_bag.dags[dag_id]
        assert dag.catchup is False
        assert dag.max_active_runs == 1
        assert dag.is_paused_upon_creation is True


@pytest.mark.parametrize("domain", DOMAIN_NAMES)
def test_domain_publish_gate_and_report_trigger_rules(dag_bag: Any, domain: str) -> None:
    """Publish requires record_dbt and reconcile with all_success; report and finish always run."""
    dag = dag_bag.dags[f"ledgerflow_{domain}"]
    publish = dag.get_task("publish")
    record_dbt = dag.get_task("record_dbt")
    reconcile = dag.get_task("reconcile")
    sla = dag.get_task("sla")
    finish_run = dag.get_task("finish_run")
    report = dag.get_task("report")
    finalize = dag.get_task("finalize")

    assert {"dbt_build", "record_dbt", "reconcile"} <= set(publish.upstream_task_ids)
    assert publish.trigger_rule == "all_success"
    assert record_dbt.trigger_rule == "all_done"
    assert reconcile.trigger_rule == "all_done"
    assert sla.trigger_rule == "all_done"
    assert finish_run.trigger_rule == "all_done"
    assert report.trigger_rule == "all_done"
    assert finalize.trigger_rule == "all_success"

    leaves = [task.task_id for task in dag.tasks if not task.downstream_task_ids]
    assert leaves == ["finalize"]
    expected_upstreams = {task.task_id for task in dag.tasks if task.task_id != "finalize"}
    assert set(finalize.upstream_task_ids) == expected_upstreams


def test_retries_only_where_safe(dag_bag: Any) -> None:
    """Only ingest and the wait for the writer slot retry; checks and publish never do."""
    for domain in ("fdic", "macro", "sec"):
        dag = dag_bag.dags[f"ledgerflow_{domain}"]
        assert "ingest" in dag.task_dict
        for task in dag.tasks:
            expected = {"ingest": 1, "start_run": 12}.get(task.task_id, 0)
            assert task.retries == expected

    crypto_dag = dag_bag.dags["ledgerflow_crypto"]
    assert "ingest" not in crypto_dag.task_dict
    assert all(task.retries == 0 for task in crypto_dag.tasks if task.task_id != "start_run")

    for extra_id in (
        "ledgerflow_serving",
        "ledgerflow_watch",
        "ledgerflow_stream_health",
        "ledgerflow_maintenance",
    ):
        assert all(task.retries == 0 for task in dag_bag.dags[extra_id].tasks)


def test_watch_dag_chain_and_paths(dag_bag: Any) -> None:
    """The watch DAG runs `run >> check` writing to `/opt/ledgerflow/reports/watch`."""
    dag = dag_bag.dags["ledgerflow_watch"]
    run_task = dag.get_task("run")
    check_task = dag.get_task("check")
    assert set(dag.task_dict) == {"run", "check"}
    assert set(run_task.downstream_task_ids) == {"check"}
    assert "--out-dir /opt/ledgerflow/reports/watch" in run_task.bash_command
    assert "--public-dir /opt/ledgerflow/reports/watch/public" in run_task.bash_command
    assert "ledgerflow.watch check" in check_task.bash_command


def test_params_env_isolation_and_jinja_syntax(dag_bag: Any) -> None:
    """Params exist on batch DAGs, never interpolate into bash_command, and templates parse cleanly."""
    assert {"repdte_from", "repdte_to", "year_from", "year_to", "force"} <= set(
        dag_bag.dags["ledgerflow_fdic"].params
    )
    assert {"year_from", "year_to", "force"} <= set(dag_bag.dags["ledgerflow_macro"].params)
    assert {"buckets", "force"} <= set(dag_bag.dags["ledgerflow_sec"].params)

    jenv = jinja2.Environment()
    for dag_id in EXPECTED_DAG_IDS:
        dag = dag_bag.dags[dag_id]
        for task in dag.tasks:
            cmd = task.bash_command
            assert "SEC_CONTACT_EMAIL" not in cmd
            assert "set -x" not in cmd
            assert "printenv" not in cmd
            assert "params." not in cmd
            assert task.append_env is True
            jenv.parse(cmd)
            for env_val in (task.env or {}).values():
                jenv.parse(env_val)


def test_build_ops_run_id_is_safe_and_deterministic() -> None:
    """Derived ops run_id contains only safe characters and stays stable across retries."""
    ts = datetime(2026, 12, 29, 22, 0, 0, tzinfo=timezone.utc)
    first = common.build_ops_run_id("macro", "scheduled__2026-12-29T22:00:00+00:00", ts)
    retry = common.build_ops_run_id("macro", "scheduled__2026-12-29T22:00:00+00:00", ts)
    manual = common.build_ops_run_id("crypto", "manual__2026-12-29T20:10:05.123456+00:00", None)

    assert first == retry
    assert first.startswith("macro-20261229T220000Z-")
    assert manual.startswith("crypto-manual__")
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,120}", first) is not None
    assert re.fullmatch(r"[A-Za-z0-9_-]{1,120}", manual) is not None


def test_every_domain_run_has_a_time_limit(dag_bag: Any) -> None:
    """A late run calls the recorder with its own domain and the same limit Airflow waits for."""
    for domain in DOMAIN_NAMES:
        (alert,) = dag_bag.dags[f"ledgerflow_{domain}"].deadline
        assert alert.callback.path == "ledgerflow.ops.late.report_late_run"
        assert alert.callback.kwargs["domain"] == domain
        assert alert.interval.total_seconds() == alert.callback.kwargs["limit_minutes"] * 60
