-- A positive label must point at a failure strictly after as_of_date and inside the horizon;
-- a negative label must have no failure date, and days_to_failure must agree with it.
select cert, as_of_date, label_faildate
from {{ ref('bank_failure_features') }}
where (failed_within_12m and (
        label_faildate is null
        or label_faildate <= as_of_date
        or label_faildate > date_add('day', {{ var('failure_label_horizon_days') }}, as_of_date)
        or days_to_failure <> date_diff('day', as_of_date, label_faildate)))
    or (not failed_within_12m and (label_faildate is not null or days_to_failure is not null))
