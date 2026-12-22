-- Point in time for ds.macro_daily: every observation date plus the availability lag is on or before the row's
-- as_of_date, and it is the latest observation usable that day (no newer observation was already public).
-- A value is NULL exactly when its observation date is NULL.
{% set lag_days = var('macro_availability_lag_days') %}
with m as (
    select * from {{ ref('macro_daily') }}
),

latest_usable as (
    select
        m.as_of_date,
        (select max(record_date) from {{ ref('fct_treasury_cash_daily') }} as c
            where date_add('day', {{ lag_days }}, c.record_date) <= m.as_of_date) as tga_latest,
        (select max(record_date) from {{ ref('fct_public_debt_daily') }} as d
            where date_add('day', {{ lag_days }}, d.record_date) <= m.as_of_date) as debt_latest,
        (select max(curve_date) from {{ ref('fct_yield_curve_daily') }} as y
            where date_add('day', {{ lag_days }}, y.curve_date) <= m.as_of_date) as yield_latest,
        (select max(rate_date) from {{ ref('fct_fx_daily') }} as f
            where date_add('day', {{ lag_days }}, f.rate_date) <= m.as_of_date) as fx_latest
    from m
)

select m.as_of_date
from m
join latest_usable as l on l.as_of_date = m.as_of_date
where date_add('day', {{ lag_days }}, m.tga_obs_date) > m.as_of_date
    or date_add('day', {{ lag_days }}, m.debt_obs_date) > m.as_of_date
    or date_add('day', {{ lag_days }}, m.yield_obs_date) > m.as_of_date
    or date_add('day', {{ lag_days }}, m.fx_obs_date) > m.as_of_date
    or m.tga_obs_date is distinct from l.tga_latest
    or m.debt_obs_date is distinct from l.debt_latest
    or m.yield_obs_date is distinct from l.yield_latest
    or m.fx_obs_date is distinct from l.fx_latest
    or (m.tga_obs_date is null) <> (m.tga_close_usd_bn is null)
    or (m.debt_obs_date is null) <> (m.debt_total_usd_tn is null)
    or (m.yield_obs_date is null) <> (m.y_10y is null)
    or (m.fx_obs_date is null) <> (m.usd_per_eur is null)
