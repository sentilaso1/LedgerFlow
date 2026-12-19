-- ds.bank_failure_features has one row per (cert, as_of_date).
select cert, as_of_date, count(*) as n
from {{ ref('bank_failure_features') }}
group by cert, as_of_date
having count(*) > 1
