-- Invariant 9 for SEC EDGAR. For every partition of the latest successful ingestion:
--   * companyfacts (partition cik_bucket=NN): facts parsed from the archive (expected_rows) = bronze rows;
--     bronze rows of the curated (taxonomy, concept, unit) combinations = silver + quarantine rows.
--   * submissions and nonreliance (partition all): expected = bronze = silver + quarantine rows.
-- Returns one row per partition that does not reconcile.
with latest as (
    select *
    from (
        select
            *,
            row_number() over (partition by dataset, partition order by finished_at desc) as rn
        from {{ source('bronze', 'ingest_manifest') }}
        where status = 'ok' and dataset in ('companyfacts', 'submissions', 'nonreliance')
    )
    where rn = 1
),

bronze_n as (
    select 'companyfacts' as dataset, _partition as partition, count(*) as n
    from {{ source('bronze', 'sec_companyfacts') }} group by _partition
    union all
    select 'submissions', 'all', count(*) from {{ source('bronze', 'sec_submissions') }}
    union all
    select 'nonreliance', 'all', count(*) from {{ source('bronze', 'sec_nonreliance') }}
),

curated_n as (
    select 'companyfacts' as dataset, _partition as partition, count(*) as n
    from {{ ref('stg_sec__facts_curated') }} group by _partition
    union all
    select 'submissions', 'all', count(*) from {{ source('bronze', 'sec_submissions') }}
    union all
    select 'nonreliance', 'all', count(*) from {{ source('bronze', 'sec_nonreliance') }}
),

processed_n as (
    select 'companyfacts' as dataset, 'cik_bucket=' || substr(cik, 9, 2) as partition, count(*) as n
    from {{ ref('sec_facts') }} group by 2
    union all
    select 'companyfacts', _partition, count(*) from {{ ref('sec_facts_quarantine') }} group by 2
    union all
    select 'submissions', 'all', count(*) from {{ ref('sec_submissions') }}
    union all
    select 'submissions', 'all', count(*) from {{ ref('sec_submissions_quarantine') }}
    union all
    select 'nonreliance', 'all', count(*) from {{ ref('sec_nonreliance') }}
    union all
    select 'nonreliance', 'all', count(*) from {{ ref('sec_nonreliance_quarantine') }}
),

processed as (
    select dataset, partition, sum(n) as n from processed_n group by 1, 2
)

select m.dataset, m.partition, m.expected_rows, m.bronze_rows, b.n as bronze_actual, c.n as curated, p.n as processed
from latest as m
left join bronze_n as b on b.dataset = m.dataset and b.partition = m.partition
left join curated_n as c on c.dataset = m.dataset and c.partition = m.partition
left join processed as p on p.dataset = m.dataset and p.partition = m.partition
where b.n is null
    or m.expected_rows <> b.n
    or m.bronze_rows <> b.n
    or coalesce(p.n, 0) <> coalesce(c.n, 0)
