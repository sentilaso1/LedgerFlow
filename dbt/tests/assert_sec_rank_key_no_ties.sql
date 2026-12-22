-- The pick among candidate facts (macro sec_rank_key) must be a total order: no two versions of one company and
-- metric may tie on (period_end, concept priority, known_from, duration closeness to 365, period_start). The last
-- element of the key, the value, is only a safety net and must never decide. Two concepts of one metric must also
-- never share a priority. Returns each tied group.
-- the tuple is hashed (xxhash64) only to keep the aggregation small under concurrent dbt threads
select cast(min(cik) as varchar) as cik, min(metric) as metric, count(*) as n
from {{ ref('fct_financial_fact') }}
group by xxhash64(to_utf8(concat_ws('|', cik, metric, cast(priority as varchar), cast(period_end as varchar),
    cast(known_from as varchar), cast(coalesce(duration_days, 365) as varchar),
    cast(coalesce(period_start, date '1970-01-01') as varchar))))
having count(*) > 1
union all
select 'seed', metric, count(*)
from {{ ref('sec_core_concepts') }}
group by metric, priority
having count(*) > 1
