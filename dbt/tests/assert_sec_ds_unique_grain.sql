-- ds.company_fundamentals_pit has one row per (cik, as_of_date).
select cik, as_of_date, count(*) as n
from {{ ref('company_fundamentals_pit') }}
group by cik, as_of_date
having count(*) > 1
