{{ config(tags=['stream']) }}

-- Rolling realized volatility per product and minute, annualised for a market that trades 24/7
-- (525,600 minutes a year). Inputs are 1 minute log returns ln(close_t / close_{t-1}) between two complete
-- bars of consecutive minutes; a missing minute or a partial bar gives no return. The row at bar_minute m uses
-- only bars with minute <= m (a window of the 60 minutes ending at m), and is usable from available_at =
-- m + 1 minute, when bar m is complete. NULL while fewer than crypto_vol_min_returns returns are in the window.
{% set min_returns = var('crypto_vol_min_returns', 10) %}
with complete_bars as (
    select product_id, bar_minute, close
    from {{ ref('crypto_bars_1m') }}
    where not is_partial_bar
),

returns as (
    select
        product_id,
        bar_minute,
        close,
        case when lag(bar_minute) over (partition by product_id order by bar_minute) = date_add('minute', -1, bar_minute)
            then ln(cast(close as double)
                / cast(lag(close) over (partition by product_id order by bar_minute) as double)) end as log_return
    from complete_bars
)

select
    product_id,
    bar_minute,
    date_add('minute', 1, bar_minute) as available_at,
    close,
    log_return,
    n_returns,
    case when n_returns >= {{ min_returns }}
        then cast(sd * sqrt(525600e0) as decimal(18, 8)) end as realized_vol_60m_annualised
from (
    select
        product_id,
        bar_minute,
        close,
        log_return,
        count(log_return) over (
            partition by product_id order by bar_minute
            range between interval '59' minute preceding and current row) as n_returns,
        stddev_samp(log_return) over (
            partition by product_id order by bar_minute
            range between interval '59' minute preceding and current row) as sd
    from returns
)
