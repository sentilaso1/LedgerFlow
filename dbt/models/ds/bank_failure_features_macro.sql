{{ config(properties={"partitioning": "ARRAY['year(as_of_date)']"}) }}

{# bank_failure_features plus the macro_daily row for the same as_of_date (an as-of join on the prediction day, so
   every macro value was usable on that day). Macro columns are NULL for as_of_date before 1990-01-01 and for
   as_of_date after the newest macro source date; every other column is bank_failure_features unchanged.
   Macro values are identical for all banks on a date. #}
select
    f.*,
    m.tga_close_usd_bn,
    m.tga_change_30d_usd_bn,
    m.debt_held_public_usd_tn,
    m.debt_total_usd_tn,
    m.debt_total_growth_1y_pct,
    m.y_3m,
    m.y_2y,
    m.y_10y,
    m.y_30y,
    m.slope_10y_2y_pp,
    m.slope_10y_3m_pp,
    m.curve_inverted_10y_3m,
    m.usd_per_eur,
    m.eur_usd_change_30d_pct,
    m.tga_obs_date,
    m.debt_obs_date,
    m.yield_obs_date,
    m.fx_obs_date
from {{ ref('bank_failure_features') }} as f
left join {{ ref('macro_daily') }} as m
    on m.as_of_date = f.as_of_date
