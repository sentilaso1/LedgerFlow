{# One row per company and fiscal year with the latest known version of each annual figure (the restated value
   where a later filing changed it). Fiscal year = calendar year of (period end - 45 days), so a year ending
   on 1 January or 31 January belongs to the year before, matching the 52/53 week and retail conventions.
   Annual = fiscal-year 10-K value of 350 to 380 days; balance sheet items are the instants on the fiscal year
   end. restated_fact_count is the number of curated concepts of that period whose current value differs from
   the one first filed. is_latest_fiscal_year marks a company's most recent fiscal year when the company has reported a year within one year of the newest year in the data (active filers). is_plausible is false (dq_flags lists why) for filer tagging errors: |net income| over 1e9 and over twice the larger of |revenue| and |assets|, assets over 1e13 or revenue over 2e12 (larger than any company); values are never changed. Money is USD, eps USD per share, percents exact decimal. #}
with annual as (
    select cik, metric, priority, concept, period_start, period_end, duration_days, value, is_restated, known_from
    from {{ ref('fct_financial_fact') }}
    where known_to is null
        and period_start is not null
        and duration_days between 350 and 380
        and fp = 'FY'
        and first_form like '10-K%'
),

instants as (
    select cik, metric, priority, period_start, period_end, duration_days, value, known_from
    from {{ ref('fct_financial_fact') }}
    where known_to is null
        and period_start is null
        and metric in ('total_assets', 'total_liabilities', 'total_equity')
),

periods as (
    select
        cik,
        period_end,
        max_by(value, {{ sec_rank_key('') }}) filter (where metric = 'revenue') as revenue,
        max_by(value, {{ sec_rank_key('') }}) filter (where metric = 'net_income') as net_income,
        max_by(value, {{ sec_rank_key('') }}) filter (where metric = 'operating_income') as operating_income,
        max_by(value, {{ sec_rank_key('') }}) filter (where metric = 'operating_cash_flow') as operating_cash_flow,
        max_by(value, {{ sec_rank_key('') }}) filter (where metric = 'eps_diluted') as eps_diluted,
        count_if(is_restated) as restated_fact_count
    from annual
    where metric in ('revenue', 'net_income', 'operating_income', 'operating_cash_flow', 'eps_diluted')
    group by cik, period_end
),

balance as (
    select
        cik,
        period_end,
        max_by(value, {{ sec_rank_key('') }}) filter (where metric = 'total_assets') as total_assets,
        max_by(value, {{ sec_rank_key('') }}) filter (where metric = 'total_liabilities') as total_liabilities,
        max_by(value, {{ sec_rank_key('') }}) filter (where metric = 'total_equity') as total_equity
    from instants
    group by cik, period_end
),

joined as (
    select
        p.cik,
        year(date_add('day', -45, p.period_end)) as fiscal_year,
        p.period_end as fy_period_end,
        p.revenue,
        p.net_income,
        p.operating_income,
        p.operating_cash_flow,
        p.eps_diluted,
        b.total_assets,
        b.total_liabilities,
        b.total_equity,
        p.restated_fact_count,
        row_number() over (
            partition by p.cik, year(date_add('day', -45, p.period_end)) order by p.period_end desc
        ) as rn
    from periods as p
    left join balance as b on b.cik = p.cik and b.period_end = p.period_end
),

ranked as (
    select
        *,
        max(fiscal_year) over (partition by cik) as latest_fiscal_year,
        max(fiscal_year) over () as newest_fiscal_year
    from joined
    where rn = 1
)
,

flagged as (
    select
        *,
        nullif(array_join(filter(array[
            case when abs(net_income) > 1e9 and abs(net_income) > 2 * greatest(abs(coalesce(revenue, 0)), abs(coalesce(total_assets, 0)))
                then 'net_income_exceeds_twice_scale' end,
            case when total_assets > 1e13 then 'total_assets_over_1e13' end,
            case when revenue > 2e12 then 'revenue_over_2e12' end
        ], x -> x is not null), ','), '') as dq_flags
    from ranked
)

select
    r.cik,
    coalesce(c.name, r.cik) as company_name,
    c.primary_ticker,
    coalesce(c.sic_division, 'Unclassified') as sic_division,
    r.fiscal_year,
    r.fy_period_end,
    (r.fiscal_year = r.latest_fiscal_year and r.latest_fiscal_year >= r.newest_fiscal_year - 1) as is_latest_fiscal_year,
    r.revenue,
    r.net_income,
    r.operating_income,
    r.operating_cash_flow,
    r.eps_diluted,
    r.total_assets,
    r.total_liabilities,
    r.total_equity,
    case when r.revenue > 0 then {{ pct('r.net_income', 'r.revenue') }} end as net_margin_pct,
    case when r.total_assets > 0 then {{ pct('r.net_income', 'r.total_assets') }} end as roa_pct,
    case when r.total_equity > 0 then {{ pct('r.net_income', 'r.total_equity') }} end as roe_pct,
    r.restated_fact_count,
    r.dq_flags is null as is_plausible,
    r.dq_flags
from flagged as r
left join {{ ref('dim_company') }} as c on c.cik = r.cik
