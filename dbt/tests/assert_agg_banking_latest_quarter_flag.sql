-- Invariant bi_aggregates_reconcile: exactly one report date is flagged latest in each BI aggregate, and it is
-- the same date as the newest fct_bank_quarter report date.
with newest as (
    select max(repdte) as repdte from {{ ref('fct_bank_quarter') }}
),

flagged as (
    select 'agg_banking_quarter' as model, repdte from {{ ref('agg_banking_quarter') }} where is_latest_quarter
    union all
    select 'agg_banking_state_quarter', repdte from {{ ref('agg_banking_state_quarter') }} where is_latest_quarter
    union all
    select 'agg_banking_size_quarter', repdte from {{ ref('agg_banking_size_quarter') }} where is_latest_quarter
)

select f.model, count(distinct f.repdte) as flagged_dates, max(f.repdte) as flagged_date, max(n.repdte) as newest
from flagged as f
cross join newest as n
group by f.model
having count(distinct f.repdte) <> 1 or max(f.repdte) <> max(n.repdte)
