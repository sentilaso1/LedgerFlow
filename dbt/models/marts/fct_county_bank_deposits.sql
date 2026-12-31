{# Grain: one row per survey year, five-digit county FIPS code, and bank certificate (year, county_fips, cert).
   Deposits are booked deposits (USD thousands) as of June 30 from the FDIC Summary of Deposits: large banks book
   customers of other places at the main office. #}
with bank_county as (
    select
        year,
        lpad(cast(county_fips as varchar), 5, '0') as county_fips,
        max(cntynamb) as bank_county_name,
        max(stalpbr) as bank_state,
        cert,
        max(namefull) as bank_name,
        count(*) as branches,
        coalesce(bool_or(bkmo = 1), false) as main_office_here,
        sum(depsumbr) as deposits_usd_k
    from {{ ref('fdic_branches') }}
    group by 1, 2, 5
),

county_window as (
    select
        year,
        county_fips,
        max(bank_county_name) over (partition by year, county_fips) as county_name,
        max(bank_state) over (partition by year, county_fips) as state,
        cert,
        bank_name,
        branches,
        main_office_here,
        deposits_usd_k,
        sum(deposits_usd_k) over (partition by year, county_fips) as county_deposits_usd_k,
        rank() over (
            partition by year, county_fips
            order by deposits_usd_k desc, cert asc
        ) as share_rank,
        count(*) over (partition by year, county_fips) as banks_in_county
    from bank_county
)

select
    year,
    county_fips,
    county_name,
    state,
    cert,
    bank_name,
    branches,
    main_office_here,
    deposits_usd_k,
    county_deposits_usd_k,
    cast(deposits_usd_k as double) / cast(nullif(county_deposits_usd_k, 0) as double) as deposit_share,
    share_rank,
    banks_in_county
from county_window
