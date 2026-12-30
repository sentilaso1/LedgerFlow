-- ds.annual_report_signs: one row per company and fiscal year end; signs use only what was filed by the filing day; an outcome never
-- precedes the filing, and is false only when its window is closed.
select 'duplicate' as problem, cik, fiscal_year_end
from {{ ref('annual_report_signs') }} group by 2, 3 having count(*) > 1
union all
select 'filing counted twice', cik, max(fiscal_year_end)
from {{ ref('annual_report_signs') }} group by cik, report_url having count(*) > 1
union all
select 'inconsistent', cik, fiscal_year_end
from {{ ref('annual_report_signs') }}
where days_to_filing not between 0 and 200
    or withdrawn_on <= filed_date
    or last_notice_before_on > filed_date
    or (last_notice_before_on is null) <> (last_notice_before_url is null)
    or (withdrawn_on is null) <> (withdrawal_url is null)
    or (has_earlier_notice and last_notice_before_on is null)
    or report_url is null
    or withdrawn_on > date_add('day', 730, filed_date)
    or (withdrawn_within_2y = false and not is_outcome_window_closed)
    or (withdrawn_within_2y is distinct from true and withdrawn_on is not null)
    or sign_count <> (case when has_earlier_notice then 1 else 0 end) + (case when is_late then 1 else 0 end)
union all
select 'missing notice', s.cik, s.fiscal_year_end
from {{ ref('annual_report_signs') }} as s
join {{ ref('sec_nonreliance') }} as n on n.cik = s.cik and n.filed = s.filed_date
where not s.has_earlier_notice
