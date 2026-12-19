-- Exactly one current version per institution.
select cert, count_if(is_current) as current_versions
from {{ ref('dim_institution') }}
group by cert
having count_if(is_current) <> 1
