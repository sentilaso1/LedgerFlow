-- Train labels look failure_label_horizon_days ahead of as_of_date, so the last train label window must
-- close before the first test as_of_date (the embargo).
with b as (
    select
        max(case when split = 'train' then as_of_date end) as max_train,
        min(case when split = 'test' then as_of_date end) as min_test
    from {{ ref('bank_failure_features') }}
)
select max_train, min_test
from b
where max_train is null
    or min_test is null
    or date_add('day', {{ var('failure_label_horizon_days') }}, max_train) >= min_test
