"""Shared helpers, run-id derivation, and bash command builders for LedgerFlow Airflow DAGs."""

from __future__ import annotations

import re
import shlex
from collections.abc import Sequence
from datetime import datetime, timezone
from typing import Any

START_DATE = datetime(2026, 1, 1, tzinfo=timezone.utc)
DEFAULT_ARGS: dict[str, Any] = {"retries": 0}

DEFAULT_LEDGERFLOW_PYTHON = "/opt/venvs/ledgerflow/bin/python"
DEFAULT_DBT_BIN = "/opt/venvs/dbt/bin/dbt"
DEFAULT_DBT_DIR = "/opt/ledgerflow/dbt"
DEFAULT_REPORTS_DIR = "/opt/ledgerflow/reports"
DEFAULT_RUNS_TMP_DIR = "/tmp/ledgerflow-runs"

REPDTE_PATTERN = r"^\d{8}$"
YEAR_FROM_PATTERN = r"^\d{4}$"
YEAR_TO_PATTERN = r"^(\d{4})?$"
SEC_BUCKETS_PATTERN = r"^\d{1,2}(-\d{1,2})?(,\d{1,2}(-\d{1,2})?)*$"

_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_DBT_SELECTOR_RE = re.compile(r"^[A-Za-z0-9_.:+*,@-]+$")
_UNSAFE_RUN_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")
_MAX_RUN_ID_LEN = 120


def build_ops_run_id(
    domain: str,
    airflow_run_id: str,
    logical_date: datetime | str | None = None,
) -> str:
    """Derive a safe, deterministic ops run_id shared by every task and retry of a run."""
    if not _IDENT_RE.match(domain):
        raise ValueError(f"invalid domain identifier: {domain!r}")
    logical_part = ""
    if isinstance(logical_date, datetime):
        logical_part = logical_date.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    elif isinstance(logical_date, str) and logical_date.strip():
        logical_part = logical_date.strip()

    raw = f"{domain}-{logical_part}-{airflow_run_id}" if logical_part else f"{domain}-{airflow_run_id}"
    cleaned = _UNSAFE_RUN_ID_RE.sub("_", raw).strip("_")
    truncated = cleaned[:_MAX_RUN_ID_LEN].strip("_")
    if not truncated:
        raise ValueError("derived empty ops run_id")
    return truncated


def base_task_env(domain: str) -> dict[str, str]:
    """Build standard Jinja-templated environment variables for BashOperator tasks."""
    if not _IDENT_RE.match(domain):
        raise ValueError(f"invalid domain identifier: {domain!r}")
    logical_ts_tpl = (
        "{{ logical_date.strftime('%Y%m%dT%H%M%SZ') "
        "if logical_date is defined and logical_date is not none else '' }}"
    )
    trigger_tpl = (
        "{{ (dag_run.run_type.value if dag_run.run_type.value is defined else dag_run.run_type) "
        "if dag_run is defined and dag_run is not none and dag_run.run_type else 'scheduled' }}"
    )
    return {
        "LF_DOMAIN": domain,
        "AF_RUN_ID": "{{ run_id }}",
        "AF_LOGICAL_TS": logical_ts_tpl,
        "LF_TRIGGER": trigger_tpl,
    }


def _normalize_dbt_select(raw: Any) -> tuple[str, ...]:
    if isinstance(raw, str):
        tokens = tuple(raw.split())
    elif isinstance(raw, Sequence):
        tokens = tuple(tok for part in raw for tok in str(part).split())
    else:
        raise TypeError(f"unsupported dbt_select value: {raw!r}")
    if not tokens:
        raise ValueError("dbt_select must not be empty")
    for token in tokens:
        if not _DBT_SELECTOR_RE.match(token):
            raise ValueError(f"unsafe dbt selector token: {token!r}")
    return tokens


def _shell_preamble(*, step_name: str | None = None) -> str:
    lines = [
        "set -euo pipefail",
        "export PYTHONNOUSERSITE=1",
        "export DBT_SEND_ANONYMOUS_USAGE_STATS=false",
        f'PY_BIN="${{LEDGERFLOW_VENV_PYTHON:-{DEFAULT_LEDGERFLOW_PYTHON}}}"',
        f'DBT_BIN="${{LEDGERFLOW_DBT_BIN:-{DEFAULT_DBT_BIN}}}"',
        f'DBT_DIR="${{LEDGERFLOW_DBT_DIR:-{DEFAULT_DBT_DIR}}}"',
        f'REPORTS_DIR="${{LEDGERFLOW_REPORTS_DIR:-{DEFAULT_REPORTS_DIR}}}"',
        f'RUNS_ROOT="${{LEDGERFLOW_RUNS_TMP_DIR:-{DEFAULT_RUNS_TMP_DIR}}}"',
        'RAW_ID="${LF_DOMAIN}-${AF_LOGICAL_TS:+${AF_LOGICAL_TS}-}${AF_RUN_ID}"',
        (
            'LF_RUN_ID="$(printf \'%s\' "$RAW_ID" '
            "| LC_ALL=C sed -E 's/[^A-Za-z0-9_-]+/_/g; s/^_+//; s/_+$//' "
            "| cut -c1-120 | LC_ALL=C sed -E 's/_+$//')\""
        ),
        'if [ -z "$LF_RUN_ID" ]; then echo "derived empty LF_RUN_ID" >&2; exit 2; fi',
        'LF_RUN_DIR="${RUNS_ROOT}/${LF_RUN_ID}"',
        'mkdir -p "${LF_RUN_DIR}/steps"',
    ]
    if step_name is not None:
        if not _IDENT_RE.match(step_name):
            raise ValueError(f"invalid step identifier: {step_name!r}")
        q_step = shlex.quote(step_name)
        lines.extend(
            [
                f"STEP_NAME={q_step}",
                'rm -f "${LF_RUN_DIR}/steps/${STEP_NAME}.ok" "${LF_RUN_DIR}/steps/${STEP_NAME}.fail"',
                (
                    "trap 'rc=$?; "
                    'if [ "$rc" -eq 0 ]; then touch "${LF_RUN_DIR}/steps/${STEP_NAME}.ok"; '
                    'else printf "%s\\n" "${STEP_NAME} exited ${rc}" '
                    '> "${LF_RUN_DIR}/steps/${STEP_NAME}.fail"; fi; '
                    'exit "$rc"\' EXIT'
                ),
            ]
        )
    return "\n".join(lines)


def build_start_run_script() -> str:
    """Bash script to migrate the ops schema and start a pipeline run."""
    return "\n".join(
        [
            _shell_preamble(step_name="start_run"),
            '"$PY_BIN" -m ledgerflow.ops migrate',
            (
                '"$PY_BIN" -m ledgerflow.ops start-run '
                '--run-id "$LF_RUN_ID" --domain "$LF_DOMAIN" --trigger "$LF_TRIGGER"'
            ),
        ]
    )


def _ingest_snippet_for_source(source: str) -> str:
    if not _IDENT_RE.match(source):
        raise ValueError(f"invalid ingest source: {source!r}")
    if source == "fdic":
        return "\n".join(
            [
                '[[ "${LF_REPDTE_FROM:-}" =~ ^[0-9]{8}$ ]] || { echo "invalid repdte_from" >&2; exit 2; }',
                '[[ "${LF_REPDTE_TO:-}" =~ ^[0-9]{8}$ ]] || { echo "invalid repdte_to" >&2; exit 2; }',
                (
                    'args=(fdic --run-id "$LF_RUN_ID" '
                    '--repdte-from "$LF_REPDTE_FROM" --repdte-to "$LF_REPDTE_TO")'
                ),
                'if [ -n "${LF_YEAR_FROM:-}" ]; then',
                '  [[ "$LF_YEAR_FROM" =~ ^[0-9]{4}$ ]] || { echo "invalid year_from" >&2; exit 2; }',
                '  args+=(--year-from "$LF_YEAR_FROM")',
                "fi",
                'if [ -n "${LF_YEAR_TO:-}" ]; then',
                '  [[ "$LF_YEAR_TO" =~ ^[0-9]{4}$ ]] || { echo "invalid year_to" >&2; exit 2; }',
                '  args+=(--year-to "$LF_YEAR_TO")',
                "fi",
                'if [ "${LF_FORCE:-0}" = "1" ]; then args+=(--force); fi',
                '"$PY_BIN" -m ledgerflow.ingest "${args[@]}"',
            ]
        )
    if source == "treasury":
        return "\n".join(
            [
                '[[ "${LF_YEAR_FROM:-}" =~ ^[0-9]{4}$ ]] || { echo "invalid year_from" >&2; exit 2; }',
                'args=(treasury --run-id "$LF_RUN_ID" --year-from "$LF_YEAR_FROM")',
                'if [ -n "${LF_YEAR_TO:-}" ]; then',
                '  [[ "$LF_YEAR_TO" =~ ^[0-9]{4}$ ]] || { echo "invalid year_to" >&2; exit 2; }',
                '  args+=(--year-to "$LF_YEAR_TO")',
                "fi",
                'if [ "${LF_FORCE:-0}" = "1" ]; then args+=(--force); fi',
                '"$PY_BIN" -m ledgerflow.ingest "${args[@]}"',
            ]
        )
    if source == "ecb":
        return "\n".join(
            [
                'args=(ecb --run-id "$LF_RUN_ID")',
                'if [ "${LF_FORCE:-0}" = "1" ]; then args+=(--force); fi',
                '"$PY_BIN" -m ledgerflow.ingest "${args[@]}"',
            ]
        )
    if source == "sec":
        bucket_re = "^[0-9]{1,2}(-[0-9]{1,2})?(,[0-9]{1,2}(-[0-9]{1,2})?)*$"
        return "\n".join(
            [
                f'[[ "${{LF_BUCKETS:-}}" =~ {bucket_re} ]] || {{ echo "invalid buckets" >&2; exit 2; }}',
                'args=(sec --run-id "$LF_RUN_ID" --buckets "$LF_BUCKETS")',
                'if [ "${LF_FORCE:-0}" = "1" ]; then args+=(--force); fi',
                '"$PY_BIN" -m ledgerflow.ingest "${args[@]}"',
            ]
        )
    quoted = shlex.quote(source)
    return "\n".join(
        [
            f'args=({quoted} --run-id "$LF_RUN_ID")',
            'if [ "${LF_FORCE:-0}" = "1" ]; then args+=(--force); fi',
            '"$PY_BIN" -m ledgerflow.ingest "${args[@]}"',
        ]
    )


def build_ingest_script(sources: Sequence[str]) -> str:
    """Bash script to run one or more ledgerflow.ingest commands sequentially."""
    if not sources:
        raise ValueError("build_ingest_script requires at least one ingest source")
    parts = [_shell_preamble(step_name="ingest")]
    parts.extend(_ingest_snippet_for_source(src) for src in sources)
    return "\n".join(parts)


def build_dbt_script(selectors: Sequence[str]) -> str:
    """Bash script to execute dbt build into a writable per-run target and log directory."""
    normalized = _normalize_dbt_select(selectors)
    select_args = " ".join(f"--select {shlex.quote(sel)}" for sel in normalized)
    return "\n".join(
        [
            _shell_preamble(step_name="dbt_build"),
            'DBT_TARGET="${LF_RUN_DIR}/dbt_target"',
            'DBT_LOGS="${LF_RUN_DIR}/dbt_logs"',
            'mkdir -p "$DBT_TARGET" "$DBT_LOGS"',
            # Tables shared with a domain that has no good run yet cannot be built; publish holds them too.
            'HELD="$("$PY_BIN" -m ledgerflow.ops held-models --domain "$LF_DOMAIN")"',
            (
                '"$DBT_BIN" build '
                '--project-dir "$DBT_DIR" '
                '--profiles-dir "$DBT_DIR" '
                '--target-path "$DBT_TARGET" '
                f'--log-path "$DBT_LOGS" {select_args} ${{HELD:+--exclude $HELD}}'
            ),
        ]
    )


def build_record_dbt_script() -> str:
    """Bash script to persist dbt run_results.json rows into ops.dq_results."""
    return "\n".join(
        [
            _shell_preamble(step_name="record_dbt"),
            'RESULTS_PATH="${LF_RUN_DIR}/dbt_target/run_results.json"',
            'if [ ! -f "$RESULTS_PATH" ]; then',
            '  echo "dbt run_results.json not found at ${RESULTS_PATH}" >&2',
            "  exit 1",
            "fi",
            '"$PY_BIN" -m ledgerflow.ops record-dbt --run-id "$LF_RUN_ID" --results "$RESULTS_PATH"',
        ]
    )


def build_reconcile_script() -> str:
    """Bash script to reconcile dataset counts for the current domain run."""
    return "\n".join(
        [
            _shell_preamble(step_name="reconcile"),
            '"$PY_BIN" -m ledgerflow.ops reconcile --run-id "$LF_RUN_ID" --domain "$LF_DOMAIN"',
        ]
    )


def build_publish_script() -> str:
    """Bash script to pin published Iceberg views after all checks pass."""
    return "\n".join(
        [
            _shell_preamble(step_name="publish"),
            '"$PY_BIN" -m ledgerflow.ops publish --run-id "$LF_RUN_ID" --domain "$LF_DOMAIN"',
        ]
    )


def build_sla_script(*, strict: bool = False) -> str:
    """Bash script to evaluate and record dataset freshness SLAs."""
    strict_flag = " --strict" if strict else ""
    return "\n".join(
        [
            _shell_preamble(step_name="sla"),
            f'"$PY_BIN" -m ledgerflow.ops sla --run-id "$LF_RUN_ID" --domain "$LF_DOMAIN"{strict_flag}',
        ]
    )


def build_finish_run_script(required_steps: Sequence[str]) -> str:
    """Bash script to mark the pipeline run success or failed in ops.pipeline_runs."""
    if not required_steps:
        raise ValueError("required_steps must not be empty")
    for step in required_steps:
        if not _IDENT_RE.match(step):
            raise ValueError(f"invalid step name: {step!r}")
    steps_list = " ".join(shlex.quote(step) for step in required_steps)
    return "\n".join(
        [
            _shell_preamble(step_name="finish_run"),
            'failed_steps=""',
            'missing_steps=""',
            f"for s in {steps_list}; do",
            '  if [ -f "${LF_RUN_DIR}/steps/${s}.ok" ]; then',
            "    continue",
            '  elif [ -f "${LF_RUN_DIR}/steps/${s}.fail" ]; then',
            '    failed_steps="${failed_steps:+${failed_steps}, }${s}"',
            "  else",
            '    missing_steps="${missing_steps:+${missing_steps}, }${s}"',
            "  fi",
            "done",
            'if [ -z "$failed_steps" ] && [ -z "$missing_steps" ]; then',
            '  "$PY_BIN" -m ledgerflow.ops finish-run --run-id "$LF_RUN_ID" --status success',
            "else",
            '  err_msg=""',
            '  if [ -n "$failed_steps" ]; then err_msg="failed: ${failed_steps}"; fi',
            '  if [ -n "$missing_steps" ]; then',
            '    err_msg="${err_msg:+${err_msg}; }not_run: ${missing_steps}"',
            "  fi",
            (
                '  "$PY_BIN" -m ledgerflow.ops finish-run '
                '--run-id "$LF_RUN_ID" --status failed --error "$err_msg"'
            ),
            "fi",
        ]
    )


def build_report_script() -> str:
    """Bash script to write the JSON and Markdown run reports."""
    return "\n".join(
        [
            _shell_preamble(step_name="report"),
            'mkdir -p "$REPORTS_DIR"',
            '"$PY_BIN" -m ledgerflow.ops report --run-id "$LF_RUN_ID" --out "$REPORTS_DIR"',
        ]
    )


def build_finalize_script() -> str:
    """Bash script for the final gate task after every upstream step succeeded."""
    return "\n".join(
        [
            _shell_preamble(),
            'rm -rf "$LF_RUN_DIR"',
            'printf \'domain %s run %s succeeded\\n\' "$LF_DOMAIN" "$LF_RUN_ID"',
        ]
    )


def build_stream_health_script() -> str:
    """Bash script for the 30-minute streaming freshness SLA probe."""
    return "\n".join(
        [
            _shell_preamble(),
            '"$PY_BIN" -m ledgerflow.ops migrate',
            (
                '"$PY_BIN" -m ledgerflow.ops start-run '
                '--run-id "$LF_RUN_ID" --domain crypto --trigger "$LF_TRIGGER"'
            ),
            (
                "trap 'rc=$?; "
                'if [ "$rc" -eq 0 ]; then '
                '"$PY_BIN" -m ledgerflow.ops finish-run --run-id "$LF_RUN_ID" --status success; '
                "else "
                '"$PY_BIN" -m ledgerflow.ops finish-run --run-id "$LF_RUN_ID" '
                '--status failed --error "crypto stream SLA failed (exit ${rc})" || true; '
                "fi; "
                'rm -rf "$LF_RUN_DIR"; '
                'exit "$rc"\' EXIT'
            ),
            '"$PY_BIN" -m ledgerflow.ops sla --run-id "$LF_RUN_ID" --domain crypto --strict',
        ]
    )


def build_maintenance_script() -> str:
    """Bash script for weekly Iceberg compaction and snapshot expiration."""
    return "\n".join(
        [
            "set -euo pipefail",
            "export PYTHONNOUSERSITE=1",
            f'PY_BIN="${{LEDGERFLOW_VENV_PYTHON:-{DEFAULT_LEDGERFLOW_PYTHON}}}"',
            'DAYS="${LF_RETENTION_DAYS:-7}"',
            '[[ "$DAYS" =~ ^[0-9]+$ ]] && [ "$DAYS" -ge 1 ] || {',
            '  echo "invalid retention_days" >&2',
            "  exit 2",
            "}",
            '"$PY_BIN" -m ledgerflow.ops migrate',
            '"$PY_BIN" -m ledgerflow.ops maintenance --retention-days "$DAYS"',
        ]
    )
