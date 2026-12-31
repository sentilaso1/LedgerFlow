{{ config(properties={"partitioning": "ARRAY['year']"}) }}

select
    {{ contract_fdic_branches_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from {{ ref('stg_fdic__branches') }}
where dq_reason is null
