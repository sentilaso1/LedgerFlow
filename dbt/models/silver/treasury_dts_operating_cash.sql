select
    {{ contract_treasury_dts_operating_cash_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_macro__treasury_dts_operating_cash') }}
where dq_reason is null
