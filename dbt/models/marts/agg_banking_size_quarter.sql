{# Grain: one row per asset size class per report date. Buckets use nominal assets; asset is USD thousands,
   so '< $100M' means asset < 100,000. Institutions without reported assets fall in 'Unknown'. #}
with sized as (
    select
        *,
        case
            when asset is null then 'Unknown'
            when asset < 100000 then '< $100M'
            when asset < 1000000 then '$100M-$1B'
            when asset < 10000000 then '$1B-$10B'
            when asset < 250000000 then '$10B-$250B'
            else '> $250B'
        end as asset_size_class
    from {{ ref('fct_bank_quarter') }}
),

banks as (
    select
        asset_size_class,
        repdte,
        {{ bank_sums() }}
    from sized
    group by 1, 2
)

select
    asset_size_class,
    case asset_size_class
        when '< $100M' then 1
        when '$100M-$1B' then 2
        when '$1B-$10B' then 3
        when '$10B-$250B' then 4
        when '> $250B' then 5
        else 6
    end as size_class_order,
    repdte,
    repdte = max(repdte) over () as is_latest_quarter,
    institutions,
    total_assets,
    total_deposits,
    total_equity,
    total_loans,
    net_income_ytd,
    net_income_annualized,
    noncurrent_assets,
    assets_reporting_noncurrent,
    uninsured_deposits,
    deposits_reporting_uninsured,
    {{ bank_ratios() }},
    banks_with_balance_gap
from banks
