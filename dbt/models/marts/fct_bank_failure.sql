{# Grain: one failure or assistance record. institution_sk is the dim_institution version valid on the
   failure date; NULL when the certificate is unknown (historic records) or no version covers the date. #}
select
    x.id,
    x.cert,
    d.institution_sk,
    x.name,
    x.city,
    x.pstalp,
    x.faildate,
    x.failyr,
    x.restype,
    x.restype1,
    x.chclass1,
    x.savr,
    x.qbfasset,
    x.qbfdep,
    x.cost,
    x.bidname
from {{ ref('fdic_failures') }} as x
left join {{ ref('dim_institution') }} as d
    on d.cert = x.cert
    and x.faildate >= d.valid_from
    and x.faildate < d.valid_to
