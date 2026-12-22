{# Month-end expansion of the candidate versions for ds.company_fundamentals_pit: one row per (version, month end
   as_of_date) on which the version is visible and not stale.
   Candidates: annual values of five flow metrics (fiscal year, a 10-K form, 350 to 380 days) and the latest
   balance sheet instants of four metrics (any form). A version is visible at as_of_date D when
   known_from + availability lag <= D < known_to + lag; it is stale once D reaches period_end plus
   sec_max_staleness_days. Month ends run from 2009-06-30 (the first mandatory XBRL year) to the last
   complete month end of the data. Materialised narrow so the selection pass stays small. #}
{{ config(materialized='table') }}
{% set lag = var('sec_availability_lag_days') %}
with bounds as (
    select last_day_of_month(date_add('month', -1, date_add('day', 1, max(known_from)))) as last_me
    from {{ ref('fct_financial_fact') }}
),

cand as (
    select
        cik,
        metric,
        priority,
        case when period_start is null then 'instant' else 'annual' end as kind,
        period_start,
        period_end,
        duration_days,
        value,
        known_from,
        date_add('day', {{ lag }}, known_from) as avail_from,
        case when known_to is null then date '9999-12-31' else date_add('day', {{ lag }}, known_to) end as avail_to
    from {{ ref('fct_financial_fact') }}
    where (
            metric in ('revenue', 'net_income', 'operating_income', 'operating_cash_flow', 'eps_diluted')
            and period_start is not null
            and duration_days between 350 and 380
            and fp = 'FY'
            and first_form like '10-K%'
        )
        or (metric in ('total_assets', 'total_liabilities', 'total_equity', 'cash') and period_start is null)
),

windowed as (
    select
        c.*,
        greatest(c.avail_from, c.period_end, date '2009-06-30') as first_d,
        least(
            last_day_of_month(date_add('month', -1,
                least(c.avail_to, date_add('day', {{ var('sec_max_staleness_days') }}, c.period_end)))),
            b.last_me
        ) as last_d
    from cand as c
    cross join bounds as b
)

select
    w.cik,
    w.metric,
    w.priority,
    w.kind,
    last_day_of_month(m.month_start) as as_of_date,
    w.period_start,
    w.period_end,
    w.duration_days,
    w.value,
    w.known_from
from windowed as w
cross join unnest(
    sequence(date_trunc('month', least(w.first_d, w.last_d)), date_trunc('month', w.last_d), interval '1' month)
) as m(month_start)
where w.first_d <= w.last_d
    and last_day_of_month(w.first_d) <= w.last_d
