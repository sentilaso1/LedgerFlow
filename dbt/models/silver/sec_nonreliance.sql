select
    {{ contract_sec_nonreliance_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_sec__nonreliance') }}
where dq_reason is null
