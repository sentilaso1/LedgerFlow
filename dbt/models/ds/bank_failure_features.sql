{{ config(properties={"partitioning": "ARRAY['year(as_of_date)']"}) }}

{# Grain: one row per (cert, as_of_date), as_of_date = repdte + report_availability_lag_days, for every call
   report in fct_bank_quarter. Every feature comes from the filing itself or from the report exactly one
   year earlier (an earlier filing of the same bank, public by then as well). Nothing is read from the
   CURRENT dim_institution version. Ratios are doubles (model inputs, not money); NULL when the
   denominator is 0 or NULL. Money inputs are USD thousands. #}
{% set lag_days = var('report_availability_lag_days') %}
{% set horizon_days = var('failure_label_horizon_days') %}

with failure_dates as (
    -- every failure date per certificate (ASSISTANCE is not a failure)
    select cert, array_agg(faildate) as faildates
    from {{ ref('fct_bank_failure') }}
    where restype = 'FAILURE' and cert is not null and faildate is not null
    group by cert
),

assistance_dates as (
    select cert, array_agg(faildate) as assistdates
    from {{ ref('fct_bank_failure') }}
    where restype = 'ASSISTANCE' and cert is not null and faildate is not null
    group by cert
),

label_cutoff as (
    -- the day the latest successful failures snapshot was taken
    select cast(max(started_at) as date) as label_cutoff_date
    from {{ source('bronze', 'ingest_manifest') }}
    where dataset = 'failures' and status = 'ok'
),

base as (
    select
        q.cert,
        date_add('day', {{ lag_days }}, q.repdte) as as_of_date,
        q.repdte as feature_report_date,
        q.institution_sk,
        q.stalp,
        q.bkclass,
        q.asset,
        q.liab,
        q.eqtot,
        q.dep,
        q.coredep,
        q.lnlsnet,
        q.depuninsured,
        q.naasset,
        q.p3asset,
        q.ore,
        q.sc,
        q.chbal,
        q.roa,
        q.roe,
        q.nimy,
        q.rbc1aaj,
        q.rbcrwaj,
        q.ntlnlsr,
        q.equity_to_assets_pct,
        q.net_loans_to_deposits_pct,
        q.uninsured_deposits_pct,
        q.noncurrent_assets_to_assets_pct,
        q.efficiency_ratio_pct,
        p.repdte as prior_year_report_date,
        p.asset as prior_asset,
        p.roa as prior_roa
    from {{ ref('fct_bank_quarter') }} as q
    -- the report exactly one year earlier; no match (a skipped or missing quarter) leaves the delta NULL
    left join {{ ref('fct_bank_quarter') }} as p
        on p.cert = q.cert
        and p.repdte = date_add('year', -1, q.repdte)
),

labelled as (
    select
        b.*,
        coalesce(f.faildates, cast(array[] as array(date))) as faildates,
        coalesce(a.assistdates, cast(array[] as array(date))) as assistdates
    from base as b
    left join failure_dates as f on f.cert = b.cert
    left join assistance_dates as a on a.cert = b.cert
),

final as (
    select
        l.cert,
        l.as_of_date,
        l.feature_report_date,
        l.prior_year_report_date,
        l.institution_sk,

        -- size (asset is USD thousands)
        case when l.asset > 0 then log10(cast(l.asset as double)) end as log10_asset,
        case when l.prior_asset > 0 and l.asset is not null
            then 100e0 * (cast(l.asset as double) / cast(l.prior_asset as double) - 1e0) end as asset_growth_1y_pct,

        -- capital
        cast(l.equity_to_assets_pct as double) as equity_to_assets_pct,
        cast(l.rbc1aaj as double) as rbc1aaj,
        cast(l.rbcrwaj as double) as rbcrwaj,

        -- asset quality
        cast(l.noncurrent_assets_to_assets_pct as double) as noncurrent_assets_to_assets_pct,
        {{ ds_ratio('l.naasset', 'l.lnlsnet') }} as noncurrent_loans_to_loans_pct,
        cast(l.ntlnlsr as double) as ntlnlsr,
        {{ ds_ratio('l.ore', 'l.asset') }} as ore_to_assets_pct,
        {{ ds_ratio('l.p3asset', 'l.asset') }} as p3asset_to_assets_pct,

        -- earnings
        cast(l.roa as double) as roa,
        cast(l.roe as double) as roe,
        cast(l.nimy as double) as nimy,
        cast(l.efficiency_ratio_pct as double) as efficiency_ratio_pct,
        case when l.prior_roa is not null and l.roa is not null
            then cast(l.roa as double) - cast(l.prior_roa as double) end as roa_change_1y,

        -- liquidity and funding
        cast(l.net_loans_to_deposits_pct as double) as net_loans_to_deposits_pct,
        {{ ds_ratio('l.coredep', 'l.asset') }} as coredep_to_assets_pct,
        cast(l.uninsured_deposits_pct as double) as uninsured_deposits_pct,
        {{ ds_ratio('l.sc', 'l.asset') }} as securities_to_assets_pct,
        {{ ds_ratio('l.chbal', 'l.asset') }} as cash_to_assets_pct,

        -- context as reported in this filing
        l.stalp,
        l.bkclass,
        coalesce(abs(l.asset - l.liab - coalesce(l.eqtot, 0)) > 10, false) as has_balance_gap,

        -- label: first FAILURE strictly after as_of_date and within the horizon
        cardinality(filter(l.faildates, d -> d > l.as_of_date and d <= date_add('day', {{ horizon_days }}, l.as_of_date))) > 0
            as failed_within_12m,
        array_min(filter(l.faildates, d -> d > l.as_of_date and d <= date_add('day', {{ horizon_days }}, l.as_of_date)))
            as label_faildate,
        cardinality(filter(l.assistdates, d -> d > l.as_of_date and d <= date_add('day', {{ horizon_days }}, l.as_of_date))) > 0
            as assisted_within_12m,
        any_match(l.faildates, d -> d <= l.as_of_date) as exited_before_as_of
    from labelled as l
)

select
    f.cert,
    f.as_of_date,
    f.feature_report_date,
    f.prior_year_report_date,
    f.institution_sk,
    f.log10_asset,
    f.asset_growth_1y_pct,
    f.equity_to_assets_pct,
    f.rbc1aaj,
    f.rbcrwaj,
    f.noncurrent_assets_to_assets_pct,
    f.noncurrent_loans_to_loans_pct,
    f.ntlnlsr,
    f.ore_to_assets_pct,
    f.p3asset_to_assets_pct,
    f.roa,
    f.roe,
    f.nimy,
    f.efficiency_ratio_pct,
    f.roa_change_1y,
    f.net_loans_to_deposits_pct,
    f.coredep_to_assets_pct,
    f.uninsured_deposits_pct,
    f.securities_to_assets_pct,
    f.cash_to_assets_pct,
    f.stalp,
    f.bkclass,
    f.has_balance_gap,
    f.failed_within_12m,
    f.label_faildate,
    date_diff('day', f.as_of_date, f.label_faildate) as days_to_failure,
    f.assisted_within_12m,
    c.label_cutoff_date,
    date_add('day', {{ horizon_days }}, f.as_of_date) <= c.label_cutoff_date as label_complete,
    case
        when date_add('day', {{ horizon_days }}, f.as_of_date) > c.label_cutoff_date then 'unlabelled'
        when f.as_of_date < date '{{ var("split_train_end") }}' then 'train'
        when f.as_of_date < date '{{ var("split_test_start") }}' then 'embargo'
        when f.as_of_date < date '{{ var("split_test_end") }}' then 'test'
        else 'oot'
    end as split
from final as f
cross join label_cutoff as c
{# banks that failed on or before as_of_date no longer exist when the prediction would be made #}
where not f.exited_before_as_of
