select
    {{ contract_ecb_fx_daily_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_macro__ecb_fx_daily') }}
where dq_reason is null
