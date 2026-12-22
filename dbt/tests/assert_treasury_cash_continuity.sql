-- Invariant 4b, continuity: the opening balance of a business day equals the closing balance of the previous
-- business day, exactly (no rounding is involved: both are the same published figure). Checked for all cash
-- accounts together and for the Federal Reserve Account / Treasury General Account alone. Measured 2026-12-22 on
-- 5,327 consecutive pairs: 0 breaks, across the 2022-04-18 layout change as well.
with ordered as (
    select
        record_date,
        opening_usd_m,
        fed_account_opening_usd_m,
        lag(closing_usd_m) over (order by record_date) as prev_closing_usd_m,
        lag(fed_account_closing_usd_m) over (order by record_date) as prev_fed_closing_usd_m
    from {{ ref('fct_treasury_cash_daily') }}
)

select *
from ordered
where prev_closing_usd_m is not null
    and (opening_usd_m <> prev_closing_usd_m or fed_account_opening_usd_m <> prev_fed_closing_usd_m)
