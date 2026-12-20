-- Invariant bi_aggregates_reconcile: failures_in_quarter over all quarters equals the FAILURE records dated
-- inside the covered window (first report date quarter start to last report date), so none is lost or doubled.
with expected as (
    select count(*) as n
    from {{ ref('fct_bank_failure') }}
    where restype = 'FAILURE'
        and faildate >= (select date_trunc('quarter', min(repdte)) from {{ ref('agg_banking_quarter') }})
        and faildate <= (select max(repdte) from {{ ref('agg_banking_quarter') }})
),

actual as (
    select sum(failures_in_quarter) as n from {{ ref('agg_banking_quarter') }}
)

select e.n as expected_failures, a.n as aggregated_failures
from expected as e
cross join actual as a
where e.n <> a.n
