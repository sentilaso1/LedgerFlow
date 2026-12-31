{{ config(
    tags=['stream'],
    materialized='incremental',
    incremental_strategy='append',
    on_schema_change='fail'
) }}

-- One row per Coinbase match; timestamps are UTC (timestamp(6) without time zone).
-- price and size are narrowed from the sink's decimal(38,12) to decimal(24,8),
-- the precision Coinbase quotes (assert_crypto_trade_decimal_lossless proves nothing is rounded), so that
-- notional = price * size is an exact decimal(38,16).
select
    product_id,
    trade_id,
    cast(trade_time at time zone 'UTC' as timestamp(6)) as trade_time,
    cast(trade_time at time zone 'UTC' as date) as trade_date,
    cast(price as decimal(24, 8)) as price,
    cast(size as decimal(24, 8)) as size,
    cast(price as decimal(24, 8)) * cast(size as decimal(24, 8)) as notional,
    side,
    -- `side` is the maker side: a maker "sell" was hit by a buying taker
    case side when 'sell' then 'buy' when 'buy' then 'sell' end as taker_side,
    sequence,
    source,
    cast(received_at at time zone 'UTC' as timestamp(6)) as received_at,
    cast(ingested_at at time zone 'UTC' as timestamp(6)) as ingested_at,
    date_diff('millisecond', trade_time, ingested_at) / 1000.0 as ingest_latency_s
from {{ source('stream', 'coinbase_trades') }} as s
{% if is_incremental() %}
-- Trades never change and the sink only inserts. Every micro batch is one atomic commit with one ingested_at, so a run adds the
-- batches that are not here yet. Comparing a few hundred batches instead of millions of trade ids keeps the query small.
-- Rebuild from the sink with: dbt run --full-refresh --select fct_crypto_trade
where cast(s.ingested_at at time zone 'UTC' as timestamp(6)) not in (select distinct ingested_at from {{ this }})
{% endif %}
