-- Invariant balance_sheet_identity: assets = liabilities + total equity (EQTOT) within the 10 USD thousand
-- rounding tolerance. Rows beyond it are legitimate filings, kept in silver and flagged balance_sheet_gap;
-- this test fails only for a gap that is NOT flagged (so it is effectively always 0).
select cert, repdte, asset, liab, eqtot, balance_gap, dq_warnings
from {{ ref('fdic_financials') }}
where abs(asset - liab - coalesce(eqtot, 0)) > 10
    and coalesce(dq_warnings, '') not like '%balance_sheet_gap%'
