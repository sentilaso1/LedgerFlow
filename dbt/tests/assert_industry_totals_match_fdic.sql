-- Invariant industry_totals_match_fdic: per report date, silver + quarantine rows and the exact sums of
-- assets and deposits equal FDIC's own server-side aggregates. Quarantined values count when castable.
with processed as (
    select
        date_format(repdte, '%Y%m%d') as repdte,
        count(*) as n,
        sum(asset) as asset,
        sum(dep) as dep
    from {{ ref('fdic_financials') }}
    group by 1
),

quarantined as (
    select
        repdte,
        count(*) as n,
        sum(try_cast(asset as decimal(38, 0))) as asset,
        sum(try_cast(dep as decimal(38, 0))) as dep
    from {{ ref('fdic_financials_quarantine') }}
    group by 1
),

bronze_dates as (
    select distinct repdte from {{ source('bronze', 'fdic_financials') }}
),

fdic as (
    select repdte, row_number() over (partition by repdte order by _ingested_at desc) as rn,
        try_cast(row_count as bigint) as n,
        try_cast(sum_asset as decimal(38, 0)) as asset,
        try_cast(sum_dep as decimal(38, 0)) as dep
    from {{ source('bronze', 'fdic_financials_agg') }}
),

ours as (
    select
        b.repdte,
        coalesce(p.n, 0) + coalesce(q.n, 0) as n,
        coalesce(p.asset, 0) + coalesce(q.asset, 0) as asset,
        coalesce(p.dep, 0) + coalesce(q.dep, 0) as dep
    from bronze_dates as b
    left join processed as p on p.repdte = b.repdte
    left join quarantined as q on q.repdte = b.repdte
)

select
    o.repdte,
    o.n as our_rows, f.n as fdic_rows,
    o.asset as our_asset, f.asset as fdic_asset,
    o.dep as our_dep, f.dep as fdic_dep
from ours as o
left join fdic as f on f.repdte = o.repdte and f.rn = 1
where f.repdte is null
    or o.n <> f.n
    or o.asset <> f.asset
    or o.dep <> f.dep
