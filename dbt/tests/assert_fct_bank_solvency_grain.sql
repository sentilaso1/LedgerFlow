-- Grain of marts.fct_bank_solvency: unique (cert, repdte), no rows before 1994-03-31,
-- and exact row count match against marts.fct_bank_quarter for repdte >= 1994-03-31.
with duplicates as (
    select
        'duplicate_key' as violation,
        cast(cert as varchar) as cert,
        cast(repdte as varchar) as repdte,
        count(*) as solvency_rows,
        cast(null as bigint) as quarter_rows
    from {{ ref('fct_bank_solvency') }}
    group by cert, repdte
    having count(*) > 1
),

counts as (
    select
        (select count(*) from {{ ref('fct_bank_solvency') }}) as solvency_rows,
        (
            select count(*)
            from {{ ref('fct_bank_quarter') }}
            where repdte >= date '1994-03-31'
        ) as quarter_rows
),

count_mismatch as (
    select
        'row_count_mismatch' as violation,
        cast(null as varchar) as cert,
        cast(null as varchar) as repdte,
        solvency_rows,
        quarter_rows
    from counts
    where solvency_rows <> quarter_rows
),

before_start as (
    select
        'before_1994_03_31' as violation,
        cast(cert as varchar) as cert,
        cast(repdte as varchar) as repdte,
        cast(1 as bigint) as solvency_rows,
        cast(0 as bigint) as quarter_rows
    from {{ ref('fct_bank_solvency') }}
    where repdte < date '1994-03-31'
)

select * from duplicates
union all
select * from count_mismatch
union all
select * from before_start
