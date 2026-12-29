-- The decimal(24,8) mart columns must equal the sink's decimal(38,12) values exactly (no rounding).
select t.product_id, t.trade_id, s.price as sink_price, t.price, s.size as sink_size, t.size
from {{ ref('fct_crypto_trade') }} t
join {{ source('stream', 'coinbase_trades') }} s
    on s.product_id = t.product_id and s.trade_id = t.trade_id
where s.price <> t.price or s.size <> t.size
