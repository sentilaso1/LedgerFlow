-- Grain uniqueness of the Treasury, yield curve and ECB silver tables (duplicates are quarantined as
-- duplicate_key, so a repeat here means the contract's primary key is not enforced).
select 'treasury_dts_operating_cash' as silver_table, count(*) as duplicate_keys
from (select record_date, src_line_nbr from {{ ref('treasury_dts_operating_cash') }} group by 1, 2 having count(*) > 1)
having count(*) > 0
union all
select 'treasury_dts_flows', count(*)
from (select record_date, src_line_nbr from {{ ref('treasury_dts_flows') }} group by 1, 2 having count(*) > 1)
having count(*) > 0
union all
select 'treasury_dts_debt', count(*)
from (select record_date, src_line_nbr from {{ ref('treasury_dts_debt') }} group by 1, 2 having count(*) > 1)
having count(*) > 0
union all
select 'treasury_debt_to_penny', count(*)
from (select record_date from {{ ref('treasury_debt_to_penny') }} group by 1 having count(*) > 1)
having count(*) > 0
union all
select 'treasury_yield_curve', count(*)
from (select curve_date, tenor from {{ ref('treasury_yield_curve') }} group by 1, 2 having count(*) > 1)
having count(*) > 0
union all
select 'ecb_fx_daily', count(*)
from (select rate_date, currency from {{ ref('ecb_fx_daily') }} group by 1, 2 having count(*) > 1)
having count(*) > 0
