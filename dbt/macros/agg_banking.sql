{# Shared measures for the BI aggregates. Everything is built from SUMS over institutions, never from averages of
   bank-level ratios, so ratios stay correct at any grouping. Money is USD thousands (decimal).
   netinc is year-to-date in call reports (Q1 = 3 months ... Q4 = 12), annualized as ytd * 4 / quarter number. #}
{% macro bank_sums() -%}
    count(*) as institutions,
    sum(asset) as total_assets,
    sum(dep) as total_deposits,
    sum(eqtot) as total_equity,
    sum(lnlsnet) as total_loans,
    sum(netinc) as net_income_ytd,
    cast(sum(netinc) as decimal(38, 4)) * 4 / quarter(repdte) as net_income_annualized,
    sum(naasset) as noncurrent_assets,
    sum(asset) filter (where naasset is not null) as assets_reporting_noncurrent,
    sum(depuninsured) as uninsured_deposits,
    sum(dep) filter (where depuninsured is not null) as deposits_reporting_uninsured,
    count(*) filter (where abs(asset - (liab + coalesce(eqtot, 0))) > 10) as banks_with_balance_gap
{%- endmacro %}

{# Ratios from the sums above (percent, decimal(24,10)); NULL when the denominator is 0 or missing. #}
{% macro bank_ratios() -%}
    {{ pct('net_income_annualized', 'total_assets') }} as roa_pct,
    {{ pct('total_equity', 'total_assets') }} as equity_to_assets_pct,
    {{ pct('noncurrent_assets', 'assets_reporting_noncurrent') }} as noncurrent_assets_to_assets_pct,
    {{ pct('total_loans', 'total_deposits') }} as net_loans_to_deposits_pct,
    {{ pct('uninsured_deposits', 'deposits_reporting_uninsured') }} as uninsured_deposits_pct
{%- endmacro %}

{# Last day of the calendar quarter containing a date (matches FDIC REPDTE). #}
{% macro quarter_end(d) -%}
    date_add('day', -1, date_add('month', 3, date_trunc('quarter', {{ d }})))
{%- endmacro %}
