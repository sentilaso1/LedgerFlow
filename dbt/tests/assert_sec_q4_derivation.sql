-- Invariant 6b: Q4 = FY - 9M. For USD flow concepts (income statement and cash flow) of the current fact
-- versions, the fourth quarter derived as fiscal year value minus the nine-month YTD value (same period start)
-- must equal the 3-month Q4 value (80 to 100 days, same period end) where a filer reports one.
-- Measured on the full data (2026-12-22): 133,801 comparable triples, 76.5 percent equal exactly, 83.7 percent
-- within 1,000 USD, 87.8 percent within the tolerance below. Documented tolerance: filers reporting in
-- thousands or millions round each figure, so the derived and the direct value agree within 2,000 USD or
-- 0.5 percent; the remaining mismatches are filings whose short or odd first fiscal periods carry a mislabelled
-- 80-100 day period (new registrants and SPACs) or later restatements of one of the three figures only.
-- The test fails when the share of comparable (FY, 9M, Q4) triples that agree within tolerance falls below
-- {{ var('sec_q4_min_match_rate') }}.
with cur as (
    select cik, concept, unit, period_start, period_end, duration_days, value
    from {{ ref('fct_financial_fact') }}
    where known_to is null
        and period_start is not null
        and statement in ('income_statement', 'cash_flow')
        and unit = 'USD'
),

triples as (
    select
        fy.cik, fy.concept, fy.period_end,
        fy.value - nine.value as derived_q4,
        q4.value as direct_q4
    from cur as fy
    join cur as nine
        on nine.cik = fy.cik and nine.concept = fy.concept and nine.unit = fy.unit
        and nine.period_start = fy.period_start and nine.duration_days between 260 and 290
    join cur as q4
        on q4.cik = fy.cik and q4.concept = fy.concept and q4.unit = fy.unit
        and q4.period_end = fy.period_end and q4.duration_days between 80 and 100
    where fy.duration_days between 350 and 380
),

rate as (
    select
        count(*) as triples,
        count_if(abs(derived_q4 - direct_q4) <= 2000
            or abs(derived_q4 - direct_q4) <= 0.005 * greatest(abs(direct_q4), 1)) as matching
    from triples
)

select triples, matching, cast(matching as double) / triples as match_rate
from rate
where triples = 0 or cast(matching as double) / triples < {{ var('sec_q4_min_match_rate') }}
