select
    {{ contract_fdic_history_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_fdic__history') }}
where dq_reason is null
