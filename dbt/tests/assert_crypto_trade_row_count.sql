-- The mart holds exactly the sink rows that existed when it was built. The sink keeps committing while the
-- stream runs, so compare against the rows ingested no later than the newest ingested_at in the mart.
with mart as (
    select count(*) as n_rows, max(ingested_at) as max_ingested_at
    from {{ ref('fct_crypto_trade') }}
),

sink as (
    select count(*) as n_rows
    from {{ source('stream', 'coinbase_trades') }}
    where cast(ingested_at at time zone 'UTC' as timestamp(6)) <= (select max_ingested_at from mart)
)

select mart.n_rows as mart_rows, sink.n_rows as sink_rows
from mart
cross join sink
where mart.n_rows <> sink.n_rows
