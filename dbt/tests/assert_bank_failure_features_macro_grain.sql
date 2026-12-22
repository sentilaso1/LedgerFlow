-- bank_failure_features_macro keeps the grain of bank_failure_features: one row per (cert, as_of_date), the same
-- rows, and the macro join neither drops nor fans out any row.
with base as (
    select count(*) as n from {{ ref('bank_failure_features') }}
),

joined as (
    select count(*) as n, count(distinct (cert, as_of_date)) as n_keys
    from {{ ref('bank_failure_features_macro') }}
)

select base.n as base_rows, joined.n as macro_rows, joined.n_keys
from base
cross join joined
where base.n <> joined.n or joined.n <> joined.n_keys
