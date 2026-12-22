-- ds.macro_daily has one row per calendar day from 1990-01-01 with no gaps, ending at the newest source date.
select min(as_of_date) as first_day, max(as_of_date) as last_day, count(*) as n_rows
from {{ ref('macro_daily') }}
having min(as_of_date) <> date '1990-01-01'
    or count(*) <> date_diff('day', min(as_of_date), max(as_of_date)) + 1
    or max(as_of_date) <> greatest(
        (select max(record_date) from {{ ref('fct_treasury_cash_daily') }}),
        (select max(record_date) from {{ ref('fct_public_debt_daily') }}),
        (select max(curve_date) from {{ ref('fct_yield_curve_daily') }}),
        (select max(rate_date) from {{ ref('fct_fx_daily') }}))
