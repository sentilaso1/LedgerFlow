{{ config(tags=['stream']) }}

-- One-minute OHLCV bars per product from fct_crypto_trade, for minutes that have at least one trade (no
-- zero-volume filler bars). open and close are the first and last trade by trade_id inside the minute.
-- The first and the last minute captured per product are usually partial (the capture started or stopped
-- mid-minute): is_partial_bar marks them and realized volatility skips them.
with bars as (
    select
        product_id,
        date_trunc('minute', trade_time) as bar_minute,
        min_by(price, trade_id) as open,
        max(price) as high,
        min(price) as low,
        max_by(price, trade_id) as close,
        sum(size) as volume,
        sum(notional) as notional,
        count(*) as trade_count,
        sum(case when taker_side = 'buy' then size else cast(0 as decimal(24, 8)) end) as buy_volume,
        sum(case when taker_side = 'sell' then size else cast(0 as decimal(24, 8)) end) as sell_volume,
        min(trade_id) as first_trade_id,
        max(trade_id) as last_trade_id
    from {{ ref('fct_crypto_trade') }}
    group by 1, 2
),

edges as (
    select product_id, min(bar_minute) as first_minute, max(bar_minute) as last_minute
    from bars
    group by 1
)

select
    b.product_id,
    b.bar_minute,
    b.open,
    b.high,
    b.low,
    b.close,
    b.volume,
    b.notional,
    cast(b.notional / nullif(b.volume, 0) as decimal(24, 8)) as vwap,
    b.trade_count,
    b.buy_volume,
    b.sell_volume,
    b.first_trade_id,
    b.last_trade_id,
    (b.bar_minute = e.first_minute or b.bar_minute = e.last_minute) as is_partial_bar
from bars b
join edges e on e.product_id = b.product_id
