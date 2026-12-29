-- Point in time: recompute every vol row from only the complete bars with minute <= bar_minute (a self join
-- bounded by the 60 minute window) and compare. A row whose stored count or vol differs used other bars,
-- for example a later one. Also available_at must be after the last bar used.
with bars as (
    select product_id, bar_minute, close
    from {{ ref('crypto_bars_1m') }}
    where not is_partial_bar
),

rets as (
    select
        b.product_id,
        b.bar_minute,
        ln(cast(b.close as double) / cast(p.close as double)) as log_return
    from bars b
    join bars p on p.product_id = b.product_id and p.bar_minute = date_add('minute', -1, b.bar_minute)
),

recomputed as (
    select
        v.product_id,
        v.bar_minute,
        count(r.log_return) as n_returns,
        stddev_samp(r.log_return) as sd,
        max(r.bar_minute) as last_bar_used
    from {{ ref('crypto_realized_vol') }} v
    left join rets r
        on r.product_id = v.product_id
        and r.bar_minute <= v.bar_minute
        and r.bar_minute > date_add('minute', -60, v.bar_minute)
    group by 1, 2
)

select v.product_id, v.bar_minute, v.n_returns, c.n_returns as expected_n, v.realized_vol_60m_annualised, c.sd
from {{ ref('crypto_realized_vol') }} v
join recomputed c on c.product_id = v.product_id and c.bar_minute = v.bar_minute
where v.n_returns <> c.n_returns
    or c.last_bar_used > v.bar_minute
    or v.available_at <> date_add('minute', 1, v.bar_minute)
    or (v.n_returns >= {{ var('crypto_vol_min_returns', 10) }}
        and abs(cast(v.realized_vol_60m_annualised as double) - c.sd * sqrt(525600e0)) > 1e-7)
    or (v.n_returns < {{ var('crypto_vol_min_returns', 10) }} and v.realized_vol_60m_annualised is not null)
