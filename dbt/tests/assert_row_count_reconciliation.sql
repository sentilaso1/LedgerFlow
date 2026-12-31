-- Invariant row_count_reconciliation: for every partition of the latest successful ingestion,
-- source-reported rows = bronze rows = silver + quarantine rows.
with latest as (
    select *
    from (
        select
            *,
            row_number() over (partition by dataset, partition order by finished_at desc) as rn
        from {{ source('bronze', 'ingest_manifest') }}
        where status = 'ok'
            and dataset in ('financials', 'securities', 'institutions', 'history', 'failures', 'branches')
    )
    where rn = 1
),

bronze_n as (
    select 'financials' as dataset, 'repdte=' || coalesce(repdte, '') as partition, count(*) as n
    from {{ source('bronze', 'fdic_financials') }} group by 2
    union all
    select 'securities' as dataset, 'repdte=' || coalesce(repdte, '') as partition, count(*) as n
    from {{ source('bronze', 'fdic_securities') }} group by 2
    union all select 'institutions', 'all', count(*) from {{ source('bronze', 'fdic_institutions') }}
    union all select 'history', 'all', count(*) from {{ source('bronze', 'fdic_history') }}
    union all select 'failures', 'all', count(*) from {{ source('bronze', 'fdic_failures') }}
    union all
    select 'branches' as dataset, 'year=' || coalesce(year, '') as partition, count(*) as n
    from {{ source('bronze', 'fdic_branches') }} group by 2
),

processed_n as (
    select 'financials' as dataset, 'repdte=' || date_format(repdte, '%Y%m%d') as partition, count(*) as n
    from {{ ref('fdic_financials') }} group by 2
    union all
    select 'financials', 'repdte=' || coalesce(repdte, ''), count(*)
    from {{ ref('fdic_financials_quarantine') }} group by 2
    union all
    select 'securities' as dataset, 'repdte=' || date_format(repdte, '%Y%m%d') as partition, count(*) as n
    from {{ ref('fdic_securities') }} group by 2
    union all
    select 'securities', 'repdte=' || coalesce(repdte, ''), count(*)
    from {{ ref('fdic_securities_quarantine') }} group by 2
    union all select 'institutions', 'all', count(*) from {{ ref('fdic_institutions') }}
    union all select 'institutions', 'all', count(*) from {{ ref('fdic_institutions_quarantine') }}
    union all select 'history', 'all', count(*) from {{ ref('fdic_history') }}
    union all select 'history', 'all', count(*) from {{ ref('fdic_history_quarantine') }}
    union all select 'failures', 'all', count(*) from {{ ref('fdic_failures') }}
    union all select 'failures', 'all', count(*) from {{ ref('fdic_failures_quarantine') }}
    union all
    select 'branches' as dataset, 'year=' || cast(year as varchar) as partition, count(*) as n
    from {{ ref('fdic_branches') }} group by 2
    union all
    select 'branches', 'year=' || coalesce(year, ''), count(*)
    from {{ ref('fdic_branches_quarantine') }} group by 2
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
