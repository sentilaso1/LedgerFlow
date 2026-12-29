{{ config(tags=['stream']) }}

-- Invariant 8 (no duplicates): the sink's MERGE on (product_id, trade_id) keeps one row per Coinbase trade.
-- Reads the sink table itself, not the mart, so a failed MERGE would show here.
select product_id, trade_id, count(*) as n_rows
from {{ source('stream', 'coinbase_trades') }}
group by 1, 2
having count(*) > 1
