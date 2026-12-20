{# Grain: one row per report date (industry total). Failures are attributed to the calendar quarter that
   contains FAILDATE; assistance transactions are not failures. Failures after the last report date have no row. #}
with banks as (
    select
        repdte,
        {{ bank_sums() }}
    from {{ ref('fct_bank_quarter') }}
    group by repdte
),

failures as (
    select
        {{ quarter_end('faildate') }} as repdte,
        count(*) as failures_in_quarter,
        sum(qbfasset) as failed_assets_in_quarter
    from {{ ref('fct_bank_failure') }}
    where restype = 'FAILURE'
    group by 1
)

select
    b.repdte,
    b.repdte = max(b.repdte) over () as is_latest_quarter,
    b.institutions,
    b.total_assets,
    b.total_deposits,
    b.total_equity,
    b.total_loans,
    b.net_income_ytd,
    b.net_income_annualized,
    b.noncurrent_assets,
    b.assets_reporting_noncurrent,
    b.uninsured_deposits,
    b.deposits_reporting_uninsured,
    {{ bank_ratios() }},
    coalesce(f.failures_in_quarter, 0) as failures_in_quarter,
    coalesce(f.failed_assets_in_quarter, 0) as failed_assets_in_quarter,
    b.banks_with_balance_gap
from banks as b
left join failures as f on f.repdte = b.repdte
