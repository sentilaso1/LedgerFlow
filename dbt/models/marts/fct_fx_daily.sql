{# Grain: one row per ECB reference day. Rates are units of the currency per 1 EUR. jpy_per_usd is the cross rate
   jpy_per_eur / usd_per_eur (units of JPY per 1 USD), rounded to 6 places. #}
with wide as (
    select
        rate_date,
    max(case when currency = 'USD' then rate_per_eur end) as usd_per_eur,
    max(case when currency = 'JPY' then rate_per_eur end) as jpy_per_eur,
    max(case when currency = 'GBP' then rate_per_eur end) as gbp_per_eur,
    max(case when currency = 'CHF' then rate_per_eur end) as chf_per_eur,
    max(case when currency = 'CNY' then rate_per_eur end) as cny_per_eur
    from {{ ref('ecb_fx_daily') }}
    group by rate_date
)

select
    *,
    cast(jpy_per_eur / nullif(usd_per_eur, 0) as decimal(18, 6)) as jpy_per_usd
from wide
