-- Invariants of marts.fct_county_bank_deposits:
-- 1. Unique grain (year, county_fips, cert).
-- 2. Shares in every (year, county_fips) with positive deposits sum to 1 within 1e-6.
-- 3. Per-year total deposits and branch count match silver.fdic_branches exactly.
-- 4. Every (year, county_fips) has share_rank = 1.
with duplicate_grain as (
    select
        cast('duplicate_grain' as varchar) as violation,
        year,
        county_fips,
        cert,
        cast(count(*) as double) as observed,
        cast(1e0 as double) as expected
    from {{ ref('fct_county_bank_deposits') }}
    group by year, county_fips, cert
    having count(*) > 1
),

bad_share_sum as (
    select
        cast('share_sum_mismatch' as varchar) as violation,
        year,
        county_fips,
        cast(null as integer) as cert,
        cast(sum(deposit_share) as double) as observed,
        cast(1e0 as double) as expected
    from {{ ref('fct_county_bank_deposits') }}
    group by year, county_fips
    having sum(deposits_usd_k) > 0
        and (
            count_if(deposit_share is null) > 0
            or abs(sum(deposit_share) - 1e0) > 1e-6
        )
),

mart_year as (
    select
        year,
        sum(branches) as branch_count,
        sum(deposits_usd_k) as deposits_usd_k
    from {{ ref('fct_county_bank_deposits') }}
    group by year
),

silver_year as (
    select
        year,
        count(*) as branch_count,
        sum(depsumbr) as deposits_usd_k
    from {{ ref('fdic_branches') }}
    group by year
),

year_totals_mismatch as (
    select
        cast('year_totals_mismatch' as varchar) as violation,
        coalesce(m.year, s.year) as year,
        cast(null as varchar) as county_fips,
        cast(null as integer) as cert,
        cast(coalesce(m.deposits_usd_k, -1) as double) as observed,
        cast(coalesce(s.deposits_usd_k, -1) as double) as expected
    from mart_year as m
    full outer join silver_year as s
        on m.year = s.year
    where m.year is null
        or s.year is null
        or m.branch_count is distinct from s.branch_count
        or m.deposits_usd_k is distinct from s.deposits_usd_k
),

missing_rank_one as (
    select
        cast('missing_share_rank_1' as varchar) as violation,
        year,
        county_fips,
        cast(null as integer) as cert,
        cast(count_if(share_rank = 1) as double) as observed,
        cast(1e0 as double) as expected
    from {{ ref('fct_county_bank_deposits') }}
    group by year, county_fips
    having count_if(share_rank = 1) <> 1
)

select * from duplicate_grain
union all
select * from bad_share_sum
union all
select * from year_totals_mismatch
union all
select * from missing_rank_one
