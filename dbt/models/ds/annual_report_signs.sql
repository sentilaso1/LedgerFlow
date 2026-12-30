{# One row per annual report (10-K) with two signs, known on the filing day, that go with a later withdrawal of the figures.
   Report: the first annual net income of a company's fiscal year, filed in a 10-K within 200 days of the year end.
   Signs: a notice of item 4.02 in the five years up to the filing day; filed more than 105 days after the year end
   (90 days for the smallest companies plus 15 after a notice of late filing).
   Outcome: a notice after the filing day and within 730 days. It is false only when the 730 days are over and the
   company filed a later 10-K in them; otherwise NULL. Never use the outcome as a feature.
   Evidence and limits: docs/experiments/2026-12-30-nonreliance-notices.md #}
with first_filed as (
    select cik, period_start, period_end, known_from as filed, value as net_income, first_accn,
        row_number() over (partition by cik, period_end order by known_from, period_start) as rn
    from {{ ref('fct_financial_fact') }}
    where concept = 'NetIncomeLoss' and unit = 'USD' and duration_days between 350 and 380
        and version_no = 1 and first_form = '10-K'
        and date_diff('day', period_end, known_from) between 0 and 200
),

reports as (
    select cik, period_end, filed, net_income, first_accn
    from (
        -- a few filings tag two year ends some days apart; the later one is the year the report is about
        select *, row_number() over (partition by cik, first_accn order by period_end desc) as filing_rn
        from first_filed
        where rn = 1
    )
    where filing_rn = 1
),

notices as (
    select cik, filed, min(accn) as accn, min(form) as form from {{ ref('sec_nonreliance') }} group by 1, 2
),

data_date as (
    -- a window is over only when both the filings and the notices are loaded up to its end
    select least((select max(known_from) from {{ ref('fct_financial_fact') }}), (select max(filed) from notices)) as d
),

counted as (
    select
        r.cik, r.period_end,
        count_if(n.filed <= r.filed and n.filed > date_add('year', -5, r.filed)) as notices_5y_before,
        min(case when n.filed > r.filed and n.filed <= date_add('day', 730, r.filed) then n.filed end) as withdrawn_on,
        max(case when n.filed <= r.filed then n.filed end) as last_notice_before_on
    from reports as r
    left join notices as n on n.cik = r.cik
    group by 1, 2
),

filed_again as (
    select distinct r.cik, r.period_end
    from reports as r
    join (
        select distinct cik, known_from from {{ ref('fct_financial_fact') }} where first_form = '10-K' and taxonomy = 'us-gaap'
    ) as f on f.cik = r.cik and f.known_from > r.filed and f.known_from <= date_add('day', 730, r.filed)
)

select
    r.cik,
    c.name as company_name,
    c.sic_division,
    coalesce(c.sic = '6770', false) as is_blank_check_company,
    r.period_end as fiscal_year_end,
    r.filed as filed_date,
    date_diff('day', r.period_end, r.filed) as days_to_filing,
    r.net_income,
    'https://www.sec.gov/Archives/edgar/data/' || cast(cast(r.cik as bigint) as varchar) || '/' || replace(r.first_accn, '-', '') || '/' as report_url,
    n.notices_5y_before,
    n.notices_5y_before > 0 as has_earlier_notice,
    n.last_notice_before_on,
    'https://www.sec.gov/Archives/edgar/data/' || cast(cast(r.cik as bigint) as varchar) || '/' || replace(b.accn, '-', '') || '/' as last_notice_before_url,
    date_diff('day', r.period_end, r.filed) > 105 as is_late,
    case when n.notices_5y_before > 0 then 1 else 0 end
        + case when date_diff('day', r.period_end, r.filed) > 105 then 1 else 0 end as sign_count,
    n.withdrawn_on,
    w.form as withdrawal_form,
    'https://www.sec.gov/Archives/edgar/data/' || cast(cast(r.cik as bigint) as varchar) || '/' || replace(w.accn, '-', '') || '/' as withdrawal_url,
    case
        when n.withdrawn_on is not null then true
        when date_add('day', 730, r.filed) <= data_date.d and a.cik is not null then false
    end as withdrawn_within_2y,
    date_add('day', 730, r.filed) <= data_date.d as is_outcome_window_closed
from reports as r
join counted as n on n.cik = r.cik and n.period_end = r.period_end
left join notices as b on b.cik = r.cik and b.filed = n.last_notice_before_on
left join notices as w on w.cik = r.cik and w.filed = n.withdrawn_on
left join filed_again as a on a.cik = r.cik and a.period_end = r.period_end
left join {{ ref('dim_company') }} as c on c.cik = r.cik
cross join data_date
