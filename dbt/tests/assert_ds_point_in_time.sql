-- Point-in-time: a row may only use a report that is public by as_of_date, and the one-year comparison
-- report must be exactly one year before the feature report (never a blind lag(4)).
select cert, as_of_date, feature_report_date, prior_year_report_date
from {{ ref('bank_failure_features') }}
where date_add('day', {{ var('report_availability_lag_days') }}, feature_report_date) > as_of_date
    or date_add('day', {{ var('report_availability_lag_days') }}, feature_report_date) <> as_of_date
    or (prior_year_report_date is not null
        and prior_year_report_date <> date_add('year', -1, feature_report_date))
    or (prior_year_report_date is null
        and (asset_growth_1y_pct is not null or roa_change_1y is not null))
