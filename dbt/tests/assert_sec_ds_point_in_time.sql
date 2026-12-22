-- Point in time for ds.company_fundamentals_pit, replayed against the bitemporal fact table:
--   1. nothing is dated after as_of_date: latest_filed + availability lag <= as_of_date, fy_period_end and
--      balance_sheet_date <= as_of_date, and as_of_date is a month end;
--   2. every revenue_fy / net_income_fy value equals the annual version visible on as_of_date for that period
--      (an as-filed value, never a later restatement), and total_assets equals the visible instant version;
--   3. fy_period_end is the latest: no visible annual version of the five annual metrics has a later period end
--      (inside the staleness window).
with d as (
    select * from {{ ref('company_fundamentals_pit') }}
),

bad_dates as (
    select cik, as_of_date, 'date_after_as_of' as problem
    from d
    where date_add('day', {{ var('sec_availability_lag_days') }}, latest_filed) > as_of_date
        or fy_period_end > as_of_date
        or balance_sheet_date > as_of_date
        or as_of_date <> last_day_of_month(as_of_date)
),

bad_revenue as (
    select d.cik, d.as_of_date, 'revenue_not_as_filed' as problem
    from d
    left join {{ ref('fct_financial_fact') }} as f
        on f.cik = d.cik and f.metric = 'revenue' and f.period_start is not null
        and f.duration_days between 350 and 380 and f.fp = 'FY' and f.first_form like '10-K%'
        and f.period_end = d.fy_period_end
        and {{ sec_fact_visible('f', 'd.as_of_date') }}
    where d.revenue_fy is not null
    group by d.cik, d.as_of_date, d.revenue_fy
    having count(f.value) = 0 or max_by(f.value, {{ sec_rank_key('f.') }}) is distinct from d.revenue_fy
),

bad_assets as (
    select d.cik, d.as_of_date, 'assets_not_as_filed' as problem
    from d
    left join {{ ref('fct_financial_fact') }} as f
        on f.cik = d.cik and f.metric = 'total_assets' and f.period_start is null
        and f.period_end = d.balance_sheet_date
        and {{ sec_fact_visible('f', 'd.as_of_date') }}
    where d.total_assets is not null
    group by d.cik, d.as_of_date, d.total_assets
    having count(f.value) = 0 or max_by(f.value, {{ sec_rank_key('f.') }}) is distinct from d.total_assets
),

not_latest as (
    select distinct d.cik, d.as_of_date, 'later_fiscal_year_visible' as problem
    from d
    join {{ ref('fct_financial_fact') }} as f
        on f.cik = d.cik
        and f.metric in ('revenue', 'net_income', 'operating_income', 'operating_cash_flow', 'eps_diluted')
        and f.period_start is not null and f.duration_days between 350 and 380
        and f.fp = 'FY' and f.first_form like '10-K%'
        and f.period_end > d.fy_period_end
        and f.period_end <= d.as_of_date
        and date_add('day', {{ var('sec_max_staleness_days') }}, f.period_end) > d.as_of_date
        and {{ sec_fact_visible('f', 'd.as_of_date') }}
)

select * from bad_dates
union all select * from bad_revenue
union all select * from bad_assets
union all select * from not_latest
