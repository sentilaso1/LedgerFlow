-- Known solvency cases on 2022-09-30:
--   cert 24735: htm_unrealized_loss = 15925000, adjusted_equity = -796000, run_risk_flag = true
--   cert 57053: run_risk_flag = false
-- Driven from expected cases so a missing row in fct_bank_solvency also returns a violation row.
with expected (cert, repdte, want_htm_loss, want_adj_equity, want_run_risk) as (
    values
        (
            24735,
            date '2022-09-30',
            cast(15925000 as decimal(20, 0)),
            cast(-796000 as decimal(20, 0)),
            true
        ),
        (
            57053,
            date '2022-09-30',
            cast(null as decimal(20, 0)),
            cast(null as decimal(20, 0)),
            false
        )
)

select
    e.cert,
    e.repdte,
    e.want_htm_loss,
    s.htm_unrealized_loss as got_htm_loss,
    e.want_adj_equity,
    s.adjusted_equity as got_adj_equity,
    e.want_run_risk,
    s.run_risk_flag as got_run_risk
from expected as e
left join {{ ref('fct_bank_solvency') }} as s
    on s.cert = e.cert
    and s.repdte = e.repdte
where s.cert is null
    or (e.want_htm_loss is not null and s.htm_unrealized_loss is distinct from e.want_htm_loss)
    or (e.want_adj_equity is not null and s.adjusted_equity is distinct from e.want_adj_equity)
    or s.run_risk_flag is distinct from e.want_run_risk
