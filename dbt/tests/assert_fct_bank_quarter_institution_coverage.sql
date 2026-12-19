-- Fewer than 0.5 percent of bank-quarters may lack a covering dim_institution version.
select count_if(institution_sk is null) as unmatched, count(*) as total
from {{ ref('fct_bank_quarter') }}
having count_if(institution_sk is null) >= 0.005 * count(*)
