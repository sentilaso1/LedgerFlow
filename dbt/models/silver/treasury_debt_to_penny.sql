select
    {{ contract_treasury_debt_to_penny_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_macro__treasury_debt_to_penny') }}
where dq_reason is null
