{{ config(tags=['stream']) }}

-- Invariant 9 for the stream: every audited micro batch accounts for all the records it read. Its invalid
-- records are all in the quarantine table, and distinct + invalid never exceeds what was read.
with quarantined as (
    select query_id, batch_id, count(*) as n_rows
    from {{ source('stream', 'coinbase_trades_quarantine') }}
    group by 1, 2
)

select b.query_id, b.batch_id, b.rows_in, b.rows_distinct, b.rows_invalid, coalesce(q.n_rows, 0) as quarantined
from {{ source('stream', 'sink_batches') }} b
left join quarantined q on q.query_id = b.query_id and q.batch_id = b.batch_id
where b.rows_invalid <> coalesce(q.n_rows, 0)
    or b.rows_distinct + b.rows_invalid > b.rows_in
    or b.rows_inserted > b.rows_distinct
