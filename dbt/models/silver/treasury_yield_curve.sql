select
    {{ contract_treasury_yield_curve_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_macro__treasury_yield_curve') }}
where dq_reason is null
