{# Grain: one row per Daily Treasury Statement business day. Treasury changed the layout on 2022-04-18, so the
   two layouts are unified here (USD millions throughout):
   - before it, the balance table lists every cash account (Federal Reserve Account, Tax and Loan Note
     Accounts, Supplementary Financing Program, Financial Institution Account, Short-Term Cash Investments).
     opening and closing are the sums over all lines, so transfers between accounts cancel; deposits and
     withdrawals are the sums of every line of table II (sub-totals excluded);
   - from it, the balance table has the Treasury General Account opening and closing balance and the published
     total deposits and total withdrawals, which are used as they stand (flows_basis = published_total).
   fed_account_* is the Federal Reserve Account (the Treasury General Account from 2021-10-01) alone. #}
with cash as (
    select
        record_date,
        max(case when account_type = 'Treasury General Account (TGA) Opening Balance' then open_today_bal end) as new_opening,
        max(case when account_type = 'Treasury General Account (TGA) Closing Balance' then open_today_bal end) as new_closing,
        max(case when account_type = 'Total TGA Deposits (Table II)' then open_today_bal end) as published_deposits,
        max(case when account_type = 'Total TGA Withdrawals (Table II) (-)' then open_today_bal end) as published_withdrawals,
        sum(case when account_type not in (
                'Treasury General Account (TGA) Opening Balance', 'Treasury General Account (TGA) Closing Balance',
                'Total TGA Deposits (Table II)', 'Total TGA Withdrawals (Table II) (-)')
            then open_today_bal end) as old_opening,
        sum(case when account_type not in (
                'Treasury General Account (TGA) Opening Balance', 'Treasury General Account (TGA) Closing Balance',
                'Total TGA Deposits (Table II)', 'Total TGA Withdrawals (Table II) (-)')
            then close_today_bal end) as old_closing,
        sum(case when account_type in ('Federal Reserve Account', 'Treasury General Account (TGA)')
            then open_today_bal end) as old_fed_opening,
        sum(case when account_type in ('Federal Reserve Account', 'Treasury General Account (TGA)')
            then close_today_bal end) as old_fed_closing,
        count(*) as n_balance_lines
    from {{ ref('treasury_dts_operating_cash') }}
    group by record_date
),

flows as (
    select
        record_date,
        count(*) as n_flow_lines,
        sum(case when transaction_type = 'Deposits' then transaction_today_amt end) as line_deposits,
        sum(case when transaction_type = 'Withdrawals' then transaction_today_amt end) as line_withdrawals
    from {{ ref('treasury_dts_flows') }}
    where coalesce(transaction_catg, '') not like 'Sub-Total%'
        and account_type not in ('Treasury General Account Total Deposits', 'Treasury General Account Total Withdrawals')
    group by record_date
)

select
    c.record_date,
    coalesce(c.new_opening, c.old_opening) as opening_usd_m,
    coalesce(c.published_deposits, f.line_deposits) as deposits_usd_m,
    coalesce(c.published_withdrawals, f.line_withdrawals) as withdrawals_usd_m,
    coalesce(c.new_closing, c.old_closing) as closing_usd_m,
    coalesce(c.new_opening, c.old_fed_opening) as fed_account_opening_usd_m,
    coalesce(c.new_closing, c.old_fed_closing) as fed_account_closing_usd_m,
    case when c.published_deposits is not null then 'published_total' else 'sum_of_lines' end as flows_basis,
    f.n_flow_lines,
    c.n_balance_lines,
    coalesce(c.new_opening, c.old_opening) + coalesce(c.published_deposits, f.line_deposits)
        - coalesce(c.published_withdrawals, f.line_withdrawals) - coalesce(c.new_closing, c.old_closing)
        as ledger_gap_usd_m
from cash as c
left join flows as f on f.record_date = c.record_date
