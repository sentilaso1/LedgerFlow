{# Grain: one row per company (cik) and month-end as_of_date from 2009-06-30 to the latest complete month end of
   the data, for companies with at least one curated value known by then.
   Point in time: only versions of facts with known_from + 1 day <= as_of_date, and (for restatements) the value
   as filed on that date, not the final one. A fiscal year block (revenue_fy ... eps_diluted_fy) is reported
   only for the latest fiscal period end among the five annual metrics, so all FY columns describe the same
   year; the balance sheet block likewise for one balance_sheet_date. Ratios are exact decimal percent and NULL
   unless every input is for the same date. #}
with fy_dates as (
    select
        cik,
        as_of_date,
        max(case when kind = 'annual' then period_end end) as fy_period_end,
        max(case when kind = 'instant' then period_end end) as balance_sheet_date,
        max(known_from) as latest_filed
    from {{ ref('stg_sec__pit_selected') }}
    group by cik, as_of_date
),

pivoted as (
    select
        d.cik,
        d.as_of_date,
        d.fy_period_end,
        d.balance_sheet_date,
        d.latest_filed,
        max(case when s.kind = 'annual' and s.period_end = d.fy_period_end and s.metric = 'revenue' then s.value end) as revenue_fy,
        max(case when s.kind = 'annual' and s.period_end = d.fy_period_end and s.metric = 'net_income' then s.value end) as net_income_fy,
        max(case when s.kind = 'annual' and s.period_end = d.fy_period_end and s.metric = 'operating_income' then s.value end) as operating_income_fy,
        max(case when s.kind = 'annual' and s.period_end = d.fy_period_end and s.metric = 'operating_cash_flow' then s.value end) as operating_cash_flow_fy,
        max(case when s.kind = 'annual' and s.period_end = d.fy_period_end and s.metric = 'eps_diluted' then s.value end) as eps_diluted_fy,
        max(case when s.kind = 'instant' and s.period_end = d.balance_sheet_date and s.metric = 'total_assets' then s.value end) as total_assets,
        max(case when s.kind = 'instant' and s.period_end = d.balance_sheet_date and s.metric = 'total_liabilities' then s.value end) as total_liabilities,
        max(case when s.kind = 'instant' and s.period_end = d.balance_sheet_date and s.metric = 'total_equity' then s.value end) as total_equity,
        max(case when s.kind = 'instant' and s.period_end = d.balance_sheet_date and s.metric = 'cash' then s.value end) as cash
    from fy_dates as d
    join {{ ref('stg_sec__pit_selected') }} as s
        on s.cik = d.cik and s.as_of_date = d.as_of_date
    group by d.cik, d.as_of_date, d.fy_period_end, d.balance_sheet_date, d.latest_filed
),

-- total assets at the fiscal year end, as known on as_of_date (the ROA denominator)
assets_at_fy_end as (
    select
        p.cik,
        p.as_of_date,
        max_by(f.value, {{ sec_rank_key('f.') }}) as assets_fy_end
    from pivoted as p
    join {{ ref('fct_financial_fact') }} as f
        on f.cik = p.cik
        and f.metric = 'total_assets'
        and f.period_start is null
        and f.period_end = p.fy_period_end
        and {{ sec_fact_visible('f', 'p.as_of_date') }}
    group by p.cik, p.as_of_date
),

-- revenue of the prior fiscal year (period end one year earlier, 52/53 week tolerant), as known on as_of_date
prior_revenue as (
    select
        p.cik,
        p.as_of_date,
        max_by(f.value, {{ sec_rank_key('f.') }}) as revenue_prior
    from pivoted as p
    join {{ ref('fct_financial_fact') }} as f
        on f.cik = p.cik
        and f.metric = 'revenue'
        and f.period_start is not null
        and f.duration_days between 350 and 380
        and f.fp = 'FY'
        and f.first_form like '10-K%'
        and f.period_end between date_add('day', -380, p.fy_period_end) and date_add('day', -350, p.fy_period_end)
        and {{ sec_fact_visible('f', 'p.as_of_date') }}
    where p.revenue_fy is not null
    group by p.cik, p.as_of_date
)

select
    p.cik,
    p.as_of_date,
    p.fy_period_end,
    p.revenue_fy,
    p.net_income_fy,
    p.operating_income_fy,
    p.operating_cash_flow_fy,
    p.eps_diluted_fy,
    p.balance_sheet_date,
    p.total_assets,
    p.total_liabilities,
    p.total_equity,
    p.cash,
    case when p.revenue_fy > 0 then {{ pct('p.net_income_fy', 'p.revenue_fy') }} end as net_margin_pct,
    case when a.assets_fy_end > 0 then {{ pct('p.net_income_fy', 'a.assets_fy_end') }} end as roa_pct,
    case when p.total_assets > 0 then {{ pct('p.total_liabilities', 'p.total_assets') }} end as liabilities_to_assets_pct,
    case when r.revenue_prior > 0 and p.revenue_fy is not null
        then {{ pct('(p.revenue_fy - r.revenue_prior)', 'r.revenue_prior') }} end as revenue_growth_yoy_pct,
    p.latest_filed,
    date_diff('day', p.latest_filed, p.as_of_date) as days_since_latest_filing,
    coalesce(c.sic_division, 'Unclassified') as sic_division,
    coalesce(
        (abs(p.net_income_fy) > 1e9
            and abs(p.net_income_fy) > 2 * greatest(abs(coalesce(p.revenue_fy, 0)), abs(coalesce(p.total_assets, 0))))
        or p.total_assets > 1e13
        or p.revenue_fy > 2e12,
        false) as has_implausible_value
from pivoted as p
left join assets_at_fy_end as a on a.cik = p.cik and a.as_of_date = p.as_of_date
left join prior_revenue as r on r.cik = p.cik and r.as_of_date = p.as_of_date
left join {{ ref('dim_company') }} as c on c.cik = p.cik
