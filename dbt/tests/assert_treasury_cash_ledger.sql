-- Invariant 4a, cash ledger: for every Daily Treasury Statement day, opening + deposits - withdrawals = closing
-- (USD millions), up to the rounding of the published whole-million figures: every figure is rounded to a
-- million separately, so the gap is at most half the number of figures that enter it. From the 2022-04-18 layout
-- the four published totals enter (bound 2); before it every flow line and every balance line enters.
-- Measured 2026-12-22 on 5,328 days (4,157 sum-of-lines, 1,171 published-total): 5,326 hold within that bound
-- (largest absolute gap on the published totals: 1; on the other sum-of-lines days: 9).
-- Two days do not hold and are real source anomalies, left in the mart and named here with their gap:
-- 2015-02-17 (+1,141) and 2016-02-08 (-221) in the sum-of-lines era; neither was traced to a single line.
select record_date, flows_basis, n_flow_lines, n_balance_lines, ledger_gap_usd_m
from {{ ref('fct_treasury_cash_daily') }}
where abs(ledger_gap_usd_m) > case
        when flows_basis = 'published_total' then 2
        else ceil((n_flow_lines + 2 * n_balance_lines) / 2.0)
    end
    and not (record_date = date '2015-02-17' and ledger_gap_usd_m = 1141)
    and not (record_date = date '2016-02-08' and ledger_gap_usd_m = -221)
