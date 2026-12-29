-- Bars reconcile to trades: per product, summed volume, notional and trade_count are equal, and every bar
-- has a consistent range (low <= open, close <= high).
with t as (
    select product_id, count(*) as trades, sum(size) as volume, sum(notional) as notional
    from {{ ref('fct_crypto_trade') }}
    group by 1
),

b as (
    select product_id, sum(trade_count) as trades, sum(volume) as volume, sum(notional) as notional,
        sum(buy_volume) + sum(sell_volume) as buy_plus_sell
    from {{ ref('crypto_bars_1m') }}
    group by 1
)

select t.product_id, t.trades, b.trades as bar_trades, t.volume, b.volume as bar_volume
from t
full outer join b on b.product_id = t.product_id
where b.product_id is null or t.product_id is null
    or t.trades <> b.trades or t.volume <> b.volume or t.notional <> b.notional or b.volume <> b.buy_plus_sell

union all

select product_id, trade_count, trade_count, volume, volume
from {{ ref('crypto_bars_1m') }}
where low > open or low > close or high < open or high < close or low > high
