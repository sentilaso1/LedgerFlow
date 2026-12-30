{{ config(properties={"partitioning": "ARRAY['year(repdte)']"}) }}

{# Grain: one row per institution (cert) per report date (repdte) for repdte >= 1994-03-31.
   Money columns are USD thousands (decimal(20,0)); percentage columns are double.
   Unrealized losses on available-for-sale securities are already reflected in GAAP equity (eqtot),
   whereas unrealized losses on held-to-maturity securities are only disclosed at fair value. #}
with joined as (
    select
        q.cert,
        q.repdte,
        date_add('day', {{ var('report_availability_lag_days') }}, q.repdte) as as_of_date,
        q.name,
        q.stalp,
        q.asset,
        q.eqtot,
        q.dep,
        q.depuninsured,
        100e0 * cast(nullif(q.depuninsured, 0) as double) / cast(nullif(q.dep, 0) as double) as uninsured_deposits_pct,
        coalesce(s.sc, q.sc) as sc,
        s.scaf,
        s.scaa,
        s.schf,
        s.scha,
        s.bro,
        cast(s.scaa - s.scaf as decimal(20, 0)) as afs_unrealized_loss,
        case
            when s.scha is null then cast(null as decimal(20, 0))
            when s.scha = 0 then cast(0 as decimal(20, 0))
            when s.schf is null or (s.schf = 0 and s.scha > 0) then cast(null as decimal(20, 0))
            else cast(s.scha - s.schf as decimal(20, 0))
        end as htm_unrealized_loss
    from {{ ref('fct_bank_quarter') }} as q
    left join {{ ref('fdic_securities') }} as s
        on s.cert = q.cert
        and s.repdte = q.repdte
    where q.repdte >= date '1994-03-31'
),

solvency as (
    select
        *,
        cast(eqtot - htm_unrealized_loss as decimal(20, 0)) as adjusted_equity,
        100e0 * cast(eqtot as double) / cast(nullif(asset, 0) as double) as equity_to_assets_pct,
        100e0 * cast(eqtot - htm_unrealized_loss as double) / cast(nullif(asset, 0) as double) as adjusted_equity_to_assets_pct,
        case
            when eqtot > 0 then 100e0 * cast(htm_unrealized_loss as double) / cast(eqtot as double)
        end as htm_loss_to_equity_pct
    from joined
)

select
    cert,
    repdte,
    as_of_date,
    name,
    stalp,
    asset,
    eqtot,
    dep,
    depuninsured,
    uninsured_deposits_pct,
    sc,
    scaf,
    scaa,
    schf,
    scha,
    bro,
    afs_unrealized_loss,
    htm_unrealized_loss,
    adjusted_equity,
    equity_to_assets_pct,
    adjusted_equity_to_assets_pct,
    htm_loss_to_equity_pct,
    coalesce(
        adjusted_equity_to_assets_pct <= {{ var('run_risk_capital_pct') }}
        and uninsured_deposits_pct >= {{ var('run_risk_uninsured_pct') }},
        false
    ) as run_risk_flag,
    (
        adjusted_equity_to_assets_pct is not null
        and uninsured_deposits_pct is not null
    ) as run_risk_assessable
from solvency
