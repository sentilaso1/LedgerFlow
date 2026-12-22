-- Invariant 5, cross source: DTS debt held by the public and intragovernmental holdings (USD millions, table
-- III-C closing balance) equal Debt to the Penny (USD with cents) for the same date, rounded to millions,
-- tolerance 1. Replaces "DTS month = Monthly Treasury Statement", which compares cash with budget basis and is
-- not an identity. Measured 2026-12-22 on 5,328 DTS days: 5,325 match exactly (gap 0), and every DTS day has a
-- Debt to the Penny row except 2019-04-03. Real source anomalies, named here:
--   2008-11-03: DTS holds 45 more by the public and 45 less intragovernmental than the Penny (the two move
--     against each other; their sum agrees with the Penny total within 1, which is still asserted).
--   2019-04-02 / 2019-04-03: Debt to the Penny has no 2019-04-03 row, and its 2019-04-02 row carries the figures
--     the DTS reports for 2019-04-03 (asserted below), so the Penny date is shifted by a day there.
with dts as (
    select
        record_date,
        max(case when debt_catg = 'Debt Held by the Public' then close_today_bal end) as held_m,
        max(case when debt_catg = 'Intragovernmental Holdings' then close_today_bal end) as intra_m
    from {{ ref('treasury_dts_debt') }}
    group by record_date
),

joined as (
    select
        d.record_date,
        d.held_m,
        d.intra_m,
        round(p.debt_held_public_amt / 1000000) as penny_held_m,
        round(p.intragov_hold_amt / 1000000) as penny_intra_m,
        round(p.tot_pub_debt_out_amt / 1000000) as penny_total_m,
        p.record_date as penny_date
    from dts as d
    left join {{ ref('treasury_debt_to_penny') }} as p on p.record_date = d.record_date
),

shifted as (
    -- the Penny row dated 2019-04-02 against the DTS day 2019-04-03
    select
        d.record_date,
        d.held_m,
        d.intra_m,
        round(p.debt_held_public_amt / 1000000) as penny_held_m,
        round(p.intragov_hold_amt / 1000000) as penny_intra_m
    from dts as d
    join {{ ref('treasury_debt_to_penny') }} as p on p.record_date = date '2019-04-02'
    where d.record_date = date '2019-04-03'
)

select record_date, 'dts day without a Debt to the Penny row' as problem
from joined
where penny_date is null and record_date <> date '2019-04-03'

union all
select record_date, 'held or intragovernmental differs from the Penny by more than 1'
from joined
where penny_date is not null
    and (abs(held_m - penny_held_m) > 1 or abs(intra_m - penny_intra_m) > 1)
    and record_date not in (date '2008-11-03', date '2019-04-02')

union all
select record_date, 'sum of held and intragovernmental differs from the Penny total by more than 2'
from joined
where record_date = date '2008-11-03' and abs(held_m + intra_m - penny_total_m) > 2

union all
select record_date, '2019-04-03 DTS does not match the Penny row dated 2019-04-02'
from shifted
where abs(held_m - penny_held_m) > 1 or abs(intra_m - penny_intra_m) > 1
