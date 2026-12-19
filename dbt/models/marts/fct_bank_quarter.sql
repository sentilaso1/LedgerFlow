{{ config(properties={"partitioning": "ARRAY['year(repdte)']"}) }}

{# Grain: one row per institution per report date. Money is USD thousands (decimal(20,0)); ratios are
   percent as decimal(24,10). institution_sk is the dim_institution version valid on the report date. #}
select
    f.cert,
    f.repdte,
    d.institution_sk,
    f.rssdid,
    f.name,
    f.stalp,
    f.bkclass,
    f.active,
    f.asset,
    f.liab,
    f.eq,
    f.eqtot,
    f.dep,
    f.depdom,
    f.depins,
    f.depuninsured,
    f.coredep,
    f.lnlsnet,
    f.ntlnls,
    f.p3asset,
    f.p9asset,
    f.naasset,
    f.ore,
    f.sc,
    f.chbal,
    f.intan,
    f.intinc,
    f.eintexp,
    f.nonii,
    f.nonix,
    f.netinc,
    f.itax,
    f.eqcdiv,
    f.numemp,
    f.roa,
    f.roe,
    f.nimy,
    f.rbc1aaj,
    f.rbcrwaj,
    f.ntlnlsr,
    f.lnlsdepr,
    f.nclnlsr,
    {{ pct('f.eqtot', 'f.asset') }} as equity_to_assets_pct,
    {{ pct('f.lnlsnet', 'f.dep') }} as net_loans_to_deposits_pct,
    {{ pct('f.depuninsured', 'f.dep') }} as uninsured_deposits_pct,
    {{ pct('f.naasset', 'f.asset') }} as noncurrent_assets_to_assets_pct,
    {{ pct('f.nonix', '(f.intinc - f.eintexp) + f.nonii') }} as efficiency_ratio_pct
from {{ ref('fdic_financials') }} as f
left join {{ ref('dim_institution') }} as d
    on d.cert = f.cert
    and f.repdte >= d.valid_from
    and f.repdte < d.valid_to
