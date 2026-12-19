{{ config(severity='warn') }}
-- Invariant merger_links_two_institutions: every merger or resolution event (211 to 225; 230 to 260 are closings) names two distinct institutions.
select id, cert, changecode, out_cert, acq_cert
from {{ ref('fdic_history') }}
where changecode between 211 and 225
    and (out_cert is null or acq_cert is null or out_cert = acq_cert)
