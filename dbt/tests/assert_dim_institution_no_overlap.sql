-- Versions of one institution must not overlap in time.
select a.cert, a.valid_from, a.valid_to, b.valid_from as other_from
from {{ ref('dim_institution') }} as a
join {{ ref('dim_institution') }} as b
    on a.cert = b.cert and a.valid_from < b.valid_from and b.valid_from < a.valid_to
