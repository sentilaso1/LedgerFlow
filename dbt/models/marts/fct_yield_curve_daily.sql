{# Grain: one row per trading day. The long silver table pivoted wide, yields in percent per year. A column is
   NULL when that maturity was not published on the day (maturities were added over time: measured first dates 1 Mo 2001-07-31, 2 Mo 2018-10-16, 4 Mo 2022-10-19, 1.5 Mo 2025-02-18, 20 Yr 1993-10-01;
   30 Yr is missing from 2002-02-19 to 2006-02-08). #}
select
    curve_date,
    max(case when tenor = '1 Mo' then yield_pct end) as y_1m,
    max(case when tenor = '1.5 Mo' then yield_pct end) as y_1_5m,
    max(case when tenor = '2 Mo' then yield_pct end) as y_2m,
    max(case when tenor = '3 Mo' then yield_pct end) as y_3m,
    max(case when tenor = '4 Mo' then yield_pct end) as y_4m,
    max(case when tenor = '6 Mo' then yield_pct end) as y_6m,
    max(case when tenor = '1 Yr' then yield_pct end) as y_1y,
    max(case when tenor = '2 Yr' then yield_pct end) as y_2y,
    max(case when tenor = '3 Yr' then yield_pct end) as y_3y,
    max(case when tenor = '5 Yr' then yield_pct end) as y_5y,
    max(case when tenor = '7 Yr' then yield_pct end) as y_7y,
    max(case when tenor = '10 Yr' then yield_pct end) as y_10y,
    max(case when tenor = '20 Yr' then yield_pct end) as y_20y,
    max(case when tenor = '30 Yr' then yield_pct end) as y_30y
from {{ ref('treasury_yield_curve') }}
group by curve_date
