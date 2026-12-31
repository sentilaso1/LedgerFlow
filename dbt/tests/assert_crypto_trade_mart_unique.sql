-- The mart is built by appending. With the row count test and the exact price test this proves that it equals a full rebuild:
-- as many rows as the sink, none twice, every one with the values of the sink.
select product_id, trade_id, count(*) as n_rows
from {{ ref('fct_crypto_trade') }}
group by 1, 2
having count(*) > 1
