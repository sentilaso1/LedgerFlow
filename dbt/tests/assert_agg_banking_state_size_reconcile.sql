-- Invariant bi_aggregates_reconcile: for every report date, the state rows and the size-class rows each add up
-- to the industry row for institutions, assets, deposits and equity.
with industry as (
    select repdte, institutions, total_assets, total_deposits, total_equity
    from {{ ref('agg_banking_quarter') }}
),

by_state as (
    select repdte, sum(institutions) as institutions, sum(total_assets) as total_assets,
        sum(total_deposits) as total_deposits, sum(total_equity) as total_equity
    from {{ ref('agg_banking_state_quarter') }}
    group by repdte
),

by_size as (
    select repdte, sum(institutions) as institutions, sum(total_assets) as total_assets,
        sum(total_deposits) as total_deposits, sum(total_equity) as total_equity
    from {{ ref('agg_banking_size_quarter') }}
    group by repdte
)

select i.repdte
from industry as i
full outer join by_state as s on s.repdte = i.repdte
full outer join by_size as z on z.repdte = coalesce(i.repdte, s.repdte)
where i.repdte is null or s.repdte is null or z.repdte is null
    or s.institutions <> i.institutions or z.institutions <> i.institutions
    or s.total_assets <> i.total_assets or z.total_assets <> i.total_assets
    or s.total_deposits <> i.total_deposits or z.total_deposits <> i.total_deposits
    or s.total_equity <> i.total_equity or z.total_equity <> i.total_equity
