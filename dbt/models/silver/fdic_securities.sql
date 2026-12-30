{{ config(properties={"partitioning": "ARRAY['year(repdte)']"}) }}

select
    {{ contract_fdic_securities_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_fdic__securities') }}
where dq_reason is null
