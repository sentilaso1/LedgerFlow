{# Grain: one row per Debt to the Penny business day. USD with cents. #}
select
    record_date,
    debt_held_public_amt as debt_held_public_usd,
    intragov_hold_amt as intragov_holdings_usd,
    tot_pub_debt_out_amt as total_public_debt_usd
from {{ ref('treasury_debt_to_penny') }}
