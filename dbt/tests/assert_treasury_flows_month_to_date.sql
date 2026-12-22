-- Invariant 4c, month to date: the published daily total of deposits (and of withdrawals) summed over the days of
-- a month equals the month-to-date amount published on the month's last business day, up to rounding (each of
-- the n daily amounts and the month-to-date amount is rounded to a million: bound (n + 1) / 2).
--
-- Scope, measured 2026-12-22: the identity is NOT true per transaction category, so it is not tested there. Of
-- 31,806 (category, month) pairs, 22,019 are listed on every business day of their month, and 465 of those differ
-- from the month-to-date amount by more than the rounding bound (amounts are reclassified between categories, for
-- example between named lines and Other Withdrawals / Unclassified); the other pairs are listed on only some days.
-- It holds on the published totals (account types Treasury General Account Total Deposits / Withdrawals, which
-- exist from 2022-04-18; the first month, 2022-04, is partial so it starts at 2022-05): 104 of 112 (month, side)
-- pairs hold. The other 8 are 4 months, and in each the deposit and the withdrawal totals are off by the same
-- amount (gaps 8,401 / 8,401 in 2022-05, 1,124 / 1,125 in 2022-12, 1,928 / 1,931 in 2025-08, 50 / 52 in
-- 2026-11), i.e. a gross-up that leaves net flow unchanged. Those months pass only when the two sides' gaps
-- agree within 3.
with months as (
    select
        date_format(date_trunc('month', record_date), '%Y-%m') as month,
        account_type,
        count(*) as n_days,
        sum(transaction_today_amt) as daily_sum,
        max_by(transaction_mtd_amt, record_date) as mtd_last_day
    from {{ ref('treasury_dts_flows') }}
    where account_type in ('Treasury General Account Total Deposits', 'Treasury General Account Total Withdrawals')
        and record_date >= date '2022-05-01'
    group by 1, 2
),

gaps as (
    select
        month,
        max(case when account_type = 'Treasury General Account Total Deposits' then daily_sum - mtd_last_day end) as deposit_gap,
        max(case when account_type = 'Treasury General Account Total Withdrawals' then daily_sum - mtd_last_day end) as withdrawal_gap,
        max(n_days) as n_days
    from months
    group by month
)

select *
from gaps
where deposit_gap is null
    or withdrawal_gap is null
    or (
        (abs(deposit_gap) > (n_days + 1) / 2.0 or abs(withdrawal_gap) > (n_days + 1) / 2.0)
        and not (
            month in ('2022-05', '2022-12', '2025-08', '2026-11')
            and abs(deposit_gap - withdrawal_gap) <= 3
        )
    )
