-- Invariant securities_components_tie:
-- 1. In silver.fdic_securities, total securities (sc) equals scaf + scha - coalesce(schtmres, 0)
--    + coalesce(sceqfv, 0) within 10 USD thousand whenever sc, scaf and scha are non-null.
--    US branches of foreign banks are left out: they file a different report without this split and have no
--    equity of their own (eqtot is null), so the solvency check never uses them. Measured 2026-12-30: all
--    rows that break the identity belong to 4 such branches.
-- 2. For every (cert, repdte) in silver.fdic_securities, sc equals marts.fct_bank_quarter.sc,
--    unless the financials row itself is in quarantine.
with component_mismatch as (
    select
        'components_gap' as violation,
        s.cert,
        s.repdte,
        cast(s.sc as decimal(24, 0)) as sc,
        cast(
            s.scaf + s.scha - coalesce(s.schtmres, 0) + coalesce(s.sceqfv, 0)
            as decimal(24, 0)
        ) as expected_sc
    from {{ ref('fdic_securities') }} as s
    inner join {{ ref('fct_bank_quarter') }} as q
        on q.cert = s.cert
        and q.repdte = s.repdte
    where q.eqtot is not null
        and s.sc is not null
        and s.scaf is not null
        and s.scha is not null
        and abs(s.sc - (s.scaf + s.scha - coalesce(s.schtmres, 0) + coalesce(s.sceqfv, 0))) > 10
),

quarter_sc_mismatch as (
    select
        'quarter_sc_mismatch' as violation,
        s.cert,
        s.repdte,
        cast(s.sc as decimal(24, 0)) as sc,
        cast(q.sc as decimal(24, 0)) as expected_sc
    from {{ ref('fdic_securities') }} as s
    left join {{ ref('fct_bank_quarter') }} as q
        on q.cert = s.cert
        and q.repdte = s.repdte
    left join {{ ref('fdic_financials_quarantine') }} as z
        on z.cert = cast(s.cert as varchar)
        and z.repdte = date_format(s.repdte, '%Y%m%d')
    where z.cert is null
        and (q.cert is null or s.sc is distinct from q.sc)
)

select * from component_mismatch
union all
select * from quarter_sc_mismatch
