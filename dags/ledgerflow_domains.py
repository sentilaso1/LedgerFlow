"""Domain orchestration DAGs generated from ledgerflow.ops.domains."""

from __future__ import annotations

from datetime import timedelta

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import DAG, DeadlineAlert, DeadlineReference, Param, SyncCallback

from ledgerflow.ops.domains import DOMAINS, DomainSpec
from ledgerflow.ops.late import report_late_run

try:
    from dags import ledgerflow_common as common
except ModuleNotFoundError:
    import ledgerflow_common as common  # type: ignore[no-redef]

DOMAIN_SCHEDULES: dict[str, str | None] = {
    "fdic": "0 6 * * 0",
    "macro": "0 22 * * 1-5",
    "sec": "0 4 * * 6",
    "crypto": None,
}

# Minutes from queueing until a run counts as late: at least four times the slowest good run so far
# (fdic 7, macro 6, sec 28 minutes), and never under 30.
RUN_LIMIT_MINUTES: dict[str, int] = {"fdic": 60, "macro": 45, "sec": 120, "crypto": 30}

INGEST_RETRY_DELAY = timedelta(minutes=2)
# start-run refuses while another domain is being rebuilt, so it waits for its turn (up to 2 hours).
START_RETRIES = 12
START_RETRY_DELAY = timedelta(minutes=10)


def _params_for_domain(domain: str) -> dict[str, Param]:
    if domain == "fdic":
        return {
            "repdte_from": Param(
                "19840331",
                type="string",
                pattern=common.REPDTE_PATTERN,
                description="First FDIC report date (YYYYMMDD).",
            ),
            "repdte_to": Param(
                "99991231",
                type="string",
                pattern=common.REPDTE_PATTERN,
                description="Last FDIC report date (YYYYMMDD).",
            ),
            "year_from": Param(
                "1994",
                type="string",
                pattern=common.YEAR_FROM_PATTERN,
                description="First Summary of Deposits year (YYYY).",
            ),
            "year_to": Param(
                "",
                type=["null", "string"],
                pattern=common.YEAR_TO_PATTERN,
                description="Last Summary of Deposits year (YYYY); blank uses the current year.",
            ),
            "force": Param(
                False,
                type="boolean",
                description="Reload partitions even when unchanged.",
            ),
        }
    if domain == "macro":
        return {
            "year_from": Param(
                "1990",
                type="string",
                pattern=common.YEAR_FROM_PATTERN,
                description="First calendar year (YYYY).",
            ),
            "year_to": Param(
                "",
                type=["null", "string"],
                pattern=common.YEAR_TO_PATTERN,
                description="Last calendar year (YYYY); blank uses the current year.",
            ),
            "force": Param(
                False,
                type="boolean",
                description="Reload partitions even when unchanged.",
            ),
        }
    if domain == "sec":
        return {
            "buckets": Param(
                "00-99",
                type="string",
                pattern=common.SEC_BUCKETS_PATTERN,
                description="CIK 2-digit bucket range or comma list.",
            ),
            "force": Param(
                False,
                type="boolean",
                description="Reload archives and buckets even when unchanged.",
            ),
        }
    return {}


def _ingest_env_for_domain(domain: str) -> dict[str, str]:
    base = common.base_task_env(domain)
    if domain == "fdic":
        return {
            **base,
            "LF_REPDTE_FROM": "{{ params.repdte_from }}",
            "LF_REPDTE_TO": "{{ params.repdte_to }}",
            "LF_YEAR_FROM": "{{ params.year_from }}",
            "LF_YEAR_TO": "{{ params.year_to or '' }}",
            "LF_FORCE": "{{ '1' if params.force else '0' }}",
        }
    if domain == "macro":
        return {
            **base,
            "LF_YEAR_FROM": "{{ params.year_from }}",
            "LF_YEAR_TO": "{{ params.year_to or '' }}",
            "LF_FORCE": "{{ '1' if params.force else '0' }}",
        }
    if domain == "sec":
        return {
            **base,
            "LF_BUCKETS": "{{ params.buckets }}",
            "LF_FORCE": "{{ '1' if params.force else '0' }}",
        }
    return base


def build_domain_dag(spec: DomainSpec) -> DAG:
    """Create the write-audit-publish DAG for one domain from ledgerflow.ops.domains."""
    domain = spec.name
    env = common.base_task_env(domain)
    schedule = DOMAIN_SCHEDULES.get(domain)

    with DAG(
        dag_id=f"ledgerflow_{domain}",
        description=f"LedgerFlow write-audit-publish pipeline for domain {domain}.",
        schedule=schedule,
        start_date=common.START_DATE,
        catchup=False,
        max_active_runs=1,
        is_paused_upon_creation=True,
        default_args=dict(common.DEFAULT_ARGS),
        params=_params_for_domain(domain),
        tags=["ledgerflow", domain],
        deadline=DeadlineAlert(
            reference=DeadlineReference.DAGRUN_QUEUED_AT,
            interval=timedelta(minutes=RUN_LIMIT_MINUTES[domain]),
            callback=SyncCallback(
                report_late_run,
                kwargs={"domain": domain, "limit_minutes": RUN_LIMIT_MINUTES[domain]},
            ),
        ),
    ) as dag:
        start_run = BashOperator(
            task_id="start_run",
            bash_command=common.build_start_run_script(),
            env=env,
            append_env=True,
            retries=START_RETRIES,
            retry_delay=START_RETRY_DELAY,
        )

        ingest: BashOperator | None = None
        if spec.ingest_commands:
            ingest = BashOperator(
                task_id="ingest",
                bash_command=common.build_ingest_script(spec.ingest_commands),
                env=_ingest_env_for_domain(domain),
                append_env=True,
                retries=1,
                retry_delay=INGEST_RETRY_DELAY,
            )

        dbt_build = BashOperator(
            task_id="dbt_build",
            bash_command=common.build_dbt_script(spec.dbt_select_args),
            env=env,
            append_env=True,
        )

        record_dbt = BashOperator(
            task_id="record_dbt",
            bash_command=common.build_record_dbt_script(),
            env=env,
            append_env=True,
            trigger_rule="all_done",
        )

        reconcile = BashOperator(
            task_id="reconcile",
            bash_command=common.build_reconcile_script(),
            env=env,
            append_env=True,
            trigger_rule="all_done",
        )

        publish = BashOperator(
            task_id="publish",
            bash_command=common.build_publish_script(),
            env=env,
            append_env=True,
            trigger_rule="all_success",
        )

        sla = BashOperator(
            task_id="sla",
            bash_command=common.build_sla_script(strict=False),
            env=env,
            append_env=True,
            trigger_rule="all_done",
        )

        pre_finish_steps: list[str] = ["start_run"]
        if ingest is not None:
            pre_finish_steps.append("ingest")
        pre_finish_steps.extend(["dbt_build", "record_dbt", "reconcile", "publish", "sla"])

        finish_run = BashOperator(
            task_id="finish_run",
            bash_command=common.build_finish_run_script(pre_finish_steps),
            env=env,
            append_env=True,
            trigger_rule="all_done",
        )

        report = BashOperator(
            task_id="report",
            bash_command=common.build_report_script(),
            env=env,
            append_env=True,
            trigger_rule="all_done",
        )

        finalize = BashOperator(
            task_id="finalize",
            bash_command=common.build_finalize_script(),
            env=env,
            append_env=True,
            trigger_rule="all_success",
        )

        if ingest is not None:
            start_run >> ingest >> dbt_build
            pre_publish = [start_run, ingest, dbt_build, record_dbt, reconcile]
            all_steps = [
                start_run,
                ingest,
                dbt_build,
                record_dbt,
                reconcile,
                publish,
                sla,
                finish_run,
                report,
            ]
        else:
            start_run >> dbt_build
            pre_publish = [start_run, dbt_build, record_dbt, reconcile]
            all_steps = [
                start_run,
                dbt_build,
                record_dbt,
                reconcile,
                publish,
                sla,
                finish_run,
                report,
            ]

        dbt_build >> [record_dbt, reconcile]
        for upstream in pre_publish:
            upstream >> publish
        publish >> sla >> finish_run >> report
        for upstream in all_steps:
            upstream >> finalize

    return dag


for _domain_spec in DOMAINS.values():
    _domain_dag = build_domain_dag(_domain_spec)
    globals()[_domain_dag.dag_id] = _domain_dag
