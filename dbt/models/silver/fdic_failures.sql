select
    {{ contract_fdic_failures_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_fdic__failures') }}
where dq_reason is null
