-- A proxy statement must not define a version of a figure: its pay table is often tagged in the wrong scale.
select cik, concept, period_end, version_no, value, first_form
from {{ ref('fct_financial_fact') }}
where first_form like 'DEF%14%' or first_form like 'PRE%14%'
