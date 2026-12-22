{# Grain: one row per calendar day, as_of_date, from 1990-01-01 to the newest source date.
   Point in time: a value observed on record date d is usable from d + macro_availability_lag_days (var, 1).
   Each source column is the latest value usable on as_of_date, carried forward over weekends, holidays and
   gaps, with *_obs_date saying which day it was observed. NULL before a source starts. Levels are exact
   decimals, derived changes and growth rates are doubles (model inputs). #}
{% set lag_days = var('macro_availability_lag_days') %}

with bounds as (
    select
        date '1990-01-01' as first_day,
        greatest(
            (select max(record_date) from {{ ref('fct_treasury_cash_daily') }}),
            (select max(record_date) from {{ ref('fct_public_debt_daily') }}),
            (select max(curve_date) from {{ ref('fct_yield_curve_daily') }}),
            (select max(rate_date) from {{ ref('fct_fx_daily') }})
        ) as last_day
),

spine as (
    -- Trino caps sequence() at 10000 entries, so build the days month by month
    select date_add('day', n, m) as as_of_date
    from bounds
    cross join unnest(sequence(first_day, last_day, interval '1' month)) as months(m)
    cross join unnest(sequence(0, 30)) as days(n)
    where date_add('day', n, m) <= last_day
        and date_trunc('month', date_add('day', n, m)) = m
),

-- every source row moves to its availability date; one row per source and availability date
cash_src as (
    select
        date_add('day', {{ lag_days }}, record_date) as avail_date,
        record_date as obs_date,
        fed_account_closing_usd_m
    from {{ ref('fct_treasury_cash_daily') }}
),

debt_src as (
    select
        date_add('day', {{ lag_days }}, record_date) as avail_date,
        record_date as obs_date,
        debt_held_public_usd,
        total_public_debt_usd
    from {{ ref('fct_public_debt_daily') }}
),

curve_src as (
    select
        date_add('day', {{ lag_days }}, curve_date) as avail_date,
        curve_date as obs_date,
        y_3m, y_2y, y_10y, y_30y
    from {{ ref('fct_yield_curve_daily') }}
),

fx_src as (
    select
        date_add('day', {{ lag_days }}, rate_date) as avail_date,
        rate_date as obs_date,
        usd_per_eur
    from {{ ref('fct_fx_daily') }}
),

joined as (
    select
        s.as_of_date,
        c.obs_date as c_obs, c.fed_account_closing_usd_m,
        d.obs_date as d_obs, d.debt_held_public_usd, d.total_public_debt_usd,
        y.obs_date as y_obs, y.y_3m, y.y_2y, y.y_10y, y.y_30y,
        f.obs_date as f_obs, f.usd_per_eur
    from spine as s
    left join cash_src as c on c.avail_date = s.as_of_date
    left join debt_src as d on d.avail_date = s.as_of_date
    left join curve_src as y on y.avail_date = s.as_of_date
    left join fx_src as f on f.avail_date = s.as_of_date
),

-- carry the latest usable observation forward (a row only changes on an availability date)
filled as (
    select
        as_of_date,
        last_value(c_obs) ignore nulls over w as tga_obs_date,
        last_value(fed_account_closing_usd_m) ignore nulls over w as tga_close_usd_m,
        last_value(d_obs) ignore nulls over w as debt_obs_date,
        last_value(debt_held_public_usd) ignore nulls over w as debt_held_public_usd,
        last_value(total_public_debt_usd) ignore nulls over w as debt_total_usd,
        last_value(y_obs) ignore nulls over w as yield_obs_date,
        last_value(y_3m) ignore nulls over w as y_3m,
        last_value(y_2y) ignore nulls over w as y_2y,
        last_value(y_10y) ignore nulls over w as y_10y,
        last_value(y_30y) ignore nulls over w as y_30y,
        last_value(f_obs) ignore nulls over w as fx_obs_date,
        last_value(usd_per_eur) ignore nulls over w as usd_per_eur
    from joined
    window w as (order by as_of_date rows between unbounded preceding and current row)
),

levels as (
    select
        as_of_date,
        tga_obs_date,
        cast(tga_close_usd_m as decimal(20, 3)) / 1000 as tga_close_usd_bn,
        debt_obs_date,
        cast(debt_held_public_usd / 1000000000000 as decimal(14, 6)) as debt_held_public_usd_tn,
        cast(debt_total_usd / 1000000000000 as decimal(14, 6)) as debt_total_usd_tn,
        debt_total_usd,
        yield_obs_date,
        y_3m, y_2y, y_10y, y_30y,
        y_10y - y_2y as slope_10y_2y_pp,
        y_10y - y_3m as slope_10y_3m_pp,
        fx_obs_date,
        usd_per_eur
    from filled
)

select
    l.as_of_date,
    l.tga_obs_date,
    l.tga_close_usd_bn,
    l.tga_close_usd_bn - p30.tga_close_usd_bn as tga_change_30d_usd_bn,
    l.debt_obs_date,
    l.debt_held_public_usd_tn,
    l.debt_total_usd_tn,
    case when p365.debt_total_usd > 0
        then 100e0 * (cast(l.debt_total_usd as double) / cast(p365.debt_total_usd as double) - 1e0) end
        as debt_total_growth_1y_pct,
    l.yield_obs_date,
    l.y_3m,
    l.y_2y,
    l.y_10y,
    l.y_30y,
    l.slope_10y_2y_pp,
    l.slope_10y_3m_pp,
    l.slope_10y_3m_pp < 0 as curve_inverted_10y_3m,
    l.fx_obs_date,
    l.usd_per_eur,
    case when p30.usd_per_eur > 0
        then 100e0 * (cast(l.usd_per_eur as double) / cast(p30.usd_per_eur as double) - 1e0) end
        as eur_usd_change_30d_pct
from levels as l
left join levels as p30 on p30.as_of_date = date_add('day', -30, l.as_of_date)
left join levels as p365 on p365.as_of_date = date_add('year', -1, l.as_of_date)
