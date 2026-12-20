-- Invariant bi_aggregates_reconcile: the industry aggregate equals the exact sums over fct_bank_quarter.
with fact as (
    select repdte, count(*) as institutions, sum(asset) as total_assets, sum(dep) as total_deposits
    from {{ ref('fct_bank_quarter') }}
    group by repdte
)

select coalesce(a.repdte, f.repdte) as repdte
from {{ ref('agg_banking_quarter') }} as a
full outer join fact as f on f.repdte = a.repdte
where a.repdte is null or f.repdte is null
    or a.institutions <> f.institutions
    or a.total_assets <> f.total_assets
    or a.total_deposits <> f.total_deposits
