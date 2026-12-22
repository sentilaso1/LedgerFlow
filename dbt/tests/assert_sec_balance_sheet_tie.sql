-- Invariant 6a: Assets = LiabilitiesAndStockholdersEquity for every (company, filing, balance sheet date) where
-- both are reported. Measured on the full data (834,606 pairs, 2026-12-22): 1,310 pairs differ, of which
--   42 have a zero on one side (placeholder tags), 652 differ by at most 1,000 USD (filers rounding to thousands
--   or millions), 107 differ by at most 1 percent, 546 by more (filer tagging errors, 708 companies, 1,115
--   filings; the SEC publishes the values as filed).
-- Documented tolerance: differences up to 1,000 USD are rounding and accepted; larger differences are counted and
-- the test fails when they exceed {{ var('sec_balance_tie_max_mismatch_rate') }} of the pairs (measured 0.083 percent).
with pairs as (
    select a.value as assets, l.value as liabilities_and_equity
    from {{ ref('sec_facts') }} as a
    join {{ ref('sec_facts') }} as l
        on l.cik = a.cik and l.accn = a.accn and l.period_end = a.period_end
    where a.concept = 'Assets' and l.concept = 'LiabilitiesAndStockholdersEquity'
        and a.period_start is null and l.period_start is null
        and a.unit = 'USD' and l.unit = 'USD'
),

rate as (
    select count(*) as pairs, count_if(abs(assets - liabilities_and_equity) > 1000) as mismatches
    from pairs
)

select pairs, mismatches, cast(mismatches as double) / pairs as mismatch_rate
from rate
where pairs = 0 or cast(mismatches as double) / pairs > {{ var('sec_balance_tie_max_mismatch_rate') }}
