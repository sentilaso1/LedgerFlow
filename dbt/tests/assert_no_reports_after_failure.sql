-- Invariant no_reports_after_failure: a bank that failed on or after 1993-01-01 files no call report after
-- its failure date. Measured 2026-12-19 against the FDIC API: 18 of 1,503 failures since 1990 kept filing
-- after the failure date, all of them failures from 1990 and 1991 (resolution-era savings institutions
-- whose reports continued under conservatorship), so earlier failures are excluded.
select f.cert, f.repdte, x.faildate
from {{ ref('fdic_financials') }} as f
join {{ ref('fdic_failures') }} as x
    on x.cert = f.cert
where x.restype = 'FAILURE'
    and x.faildate >= date '1993-01-01'
    and f.repdte > x.faildate
