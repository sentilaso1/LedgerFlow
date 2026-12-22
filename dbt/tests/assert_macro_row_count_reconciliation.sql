-- Invariant 9 for the Treasury, yield curve and ECB datasets: for every partition of the latest successful
-- ingestion, source-reported rows = bronze rows = silver + quarantine rows.
-- Fiscal Data partitions are calendar years (`_partition` = year=YYYY, silver partition = year of record_date).
-- Yield curve (a wide row is identified by partition, run, page and row, since pages restart in every year): bronze is one wide row per day, silver is long (one row per day and published maturity), so a
-- bronze row is counted once if it is represented in silver, in quarantine, or has no published maturity at all.
-- ECB: one partition `all` (manifest dataset fx_daily), silver + quarantine = bronze.
with latest as (
    select *
    from (
        select
            *,
            row_number() over (partition by dataset, partition order by finished_at desc) as rn
        from {{ source('bronze', 'ingest_manifest') }}
        where status = 'ok'
            and dataset in ('dts_operating_cash', 'dts_deposits_withdrawals', 'dts_debt_subject_to_limit',
                            'debt_to_penny', 'yield_curve', 'fx_daily')
    )
    where rn = 1
),

bronze_n as (
    select 'dts_operating_cash' as dataset, _partition as partition, count(*) as n
    from {{ source('bronze', 'treasury_dts_operating_cash') }} group by 2
    union all select 'dts_deposits_withdrawals', _partition, count(*)
    from {{ source('bronze', 'treasury_dts_deposits_withdrawals') }} group by 2
    union all select 'dts_debt_subject_to_limit', _partition, count(*)
    from {{ source('bronze', 'treasury_dts_debt_subject_to_limit') }} group by 2
    union all select 'debt_to_penny', _partition, count(*)
    from {{ source('bronze', 'treasury_debt_to_penny') }} group by 2
    union all select 'yield_curve', _partition, count(*)
    from {{ source('bronze', 'treasury_yield_curve') }} group by 2
    union all select 'fx_daily', 'all', count(*)
    from {{ source('bronze', 'ecb_fx_daily') }}
),

-- wide yield rows (run, page, row) represented by silver or quarantine, by year partition
yield_represented as (
    select
        'year=' || cast(year(curve_date) as varchar) as partition,
        split_part(_row_key, '|', 1) || '|' || split_part(_row_key, '|', 2) || '|' || split_part(_row_key, '|', 3) as wide_row
    from {{ ref('stg_macro__treasury_yield_curve') }}
    where dq_reason is null
    union
    select
        _partition,
        _run_id || '|' || cast(_page as varchar) || '|' || cast(_row_in_page as varchar)
    from {{ ref('treasury_yield_curve_quarantine') }}
),

yield_no_maturity as (
    select
        b._partition as partition,
        b._run_id || '|' || cast(b._page as varchar) || '|' || cast(b._row_in_page as varchar) as wide_row
    from {{ source('bronze', 'treasury_yield_curve') }} as b
    where not exists (
        select 1
        from {{ ref('stg_macro__yield_curve_long') }} as l
        where l._partition = b._partition and l._run_id = b._run_id and l._page = b._page and l._row_in_page = b._row_in_page
    )
),

processed_n as (
    select 'dts_operating_cash' as dataset, 'year=' || cast(year(record_date) as varchar) as partition, count(*) as n
    from {{ ref('treasury_dts_operating_cash') }} group by 2
    union all select 'dts_operating_cash', _partition, count(*) from {{ ref('treasury_dts_operating_cash_quarantine') }} group by 2
    union all select 'dts_deposits_withdrawals', 'year=' || cast(year(record_date) as varchar), count(*)
    from {{ ref('treasury_dts_flows') }} group by 2
    union all select 'dts_deposits_withdrawals', _partition, count(*) from {{ ref('treasury_dts_flows_quarantine') }} group by 2
    union all select 'dts_debt_subject_to_limit', 'year=' || cast(year(record_date) as varchar), count(*)
    from {{ ref('treasury_dts_debt') }} group by 2
    union all select 'dts_debt_subject_to_limit', _partition, count(*) from {{ ref('treasury_dts_debt_quarantine') }} group by 2
    union all select 'debt_to_penny', 'year=' || cast(year(record_date) as varchar), count(*)
    from {{ ref('treasury_debt_to_penny') }} group by 2
    union all select 'debt_to_penny', _partition, count(*) from {{ ref('treasury_debt_to_penny_quarantine') }} group by 2
    union all select 'yield_curve', partition, count(*)
    from (select partition, wide_row from yield_represented union select partition, wide_row from yield_no_maturity)
    group by 2
    union all select 'fx_daily', 'all', count(*) from {{ ref('ecb_fx_daily') }}
    union all select 'fx_daily', 'all', count(*) from {{ ref('ecb_fx_daily_quarantine') }}
),

processed as (
    select dataset, partition, sum(n) as n from processed_n group by 1, 2
)

select m.dataset, m.partition, m.expected_rows, m.bronze_rows, b.n as bronze_actual, p.n as processed
from latest as m
left join bronze_n as b on b.dataset = m.dataset and b.partition = m.partition
left join processed as p on p.dataset = m.dataset and p.partition = m.partition
where b.n is null
    or m.expected_rows <> b.n
    or m.bronze_rows <> b.n
    or coalesce(p.n, 0) <> b.n
