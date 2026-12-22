select
    {{ contract_sec_submissions_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_sec__submissions') }}
where dq_reason is null
