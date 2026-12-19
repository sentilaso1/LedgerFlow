-- A bank that failed on or before as_of_date no longer exists when the prediction is made.
select d.cert, d.as_of_date, x.faildate
from {{ ref('bank_failure_features') }} as d
join {{ ref('fct_bank_failure') }} as x
    on x.cert = d.cert
where x.restype = 'FAILURE'
    and x.faildate <= d.as_of_date
