-- Invariant 8 (no gaps): Coinbase trade_ids are consecutive per product, so inside the captured range
-- (min to max trade_id) every id must be present. Each returned row is a gap: the ids missing after trade_id.
select
    product_id,
    prev_trade_id as gap_after_trade_id,
    trade_id as gap_before_trade_id,
    trade_id - prev_trade_id - 1 as missing_trades
from (
    select
        product_id,
        trade_id,
        lag(trade_id) over (partition by product_id order by trade_id) as prev_trade_id
    from {{ ref('fct_crypto_trade') }}
)
where trade_id - prev_trade_id > 1
