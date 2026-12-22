{# Restatement rate by the year a fact was first filed: of the facts (company, concept, unit, period) first
   reported that year, how many later changed value. A fact is restated exactly when its first version has a
   known_to. Grouped by statement and period kind (annual = 350-380 days, instant, other duration).
   Recent years are right-censored: facts filed lately have had little time to be restated. #}
select
    year(known_from) as first_filed_year,
    statement,
    case
        when period_start is null then 'instant'
        when duration_days between 350 and 380 then 'annual'
        else 'other_duration'
    end as period_kind,
    count(*) as fact_count,
    count_if(known_to is not null) as restated_fact_count
from {{ ref('fct_financial_fact') }}
where version_no = 1
group by 1, 2, 3
