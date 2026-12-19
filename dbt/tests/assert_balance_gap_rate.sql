-- Flagged balance_sheet_gap rows must stay under 0.1% of silver (measured 0.068% on 2026-12-19).
select count_if(dq_warnings like '%balance_sheet_gap%') as flagged, count(*) as total
from {{ ref('fdic_financials') }}
having count_if(dq_warnings like '%balance_sheet_gap%') > 0.001 * count(*)
