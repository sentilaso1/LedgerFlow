select
    {{ contract_fdic_institutions_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_fdic__institutions') }}
where dq_reason is null
