{# Point-in-time access to the bitemporal fact table.
   sec_fact_visible(alias, as_of_expr): SQL predicate true when the version of `alias` was known on the date.
   A filing is public the day after its filing date (var sec_availability_lag_days), so a version is visible
   when known_from + lag <= as_of < known_to + lag (known_to is exclusive; NULL = still current).
   sec_facts_as_of(as_of_expr): the version of every key known on a date. as_of_expr is a SQL date expression,
   for example date '2015-06-30'. Example:
       select * from ({{ sec_facts_as_of("date '2015-06-30'") }}) where cik = '0000320193' #}
{% macro sec_fact_visible(alias, as_of_expr) -%}
date_add('day', {{ var('sec_availability_lag_days') }}, {{ alias }}.known_from) <= {{ as_of_expr }}
    and ({{ alias }}.known_to is null
        or {{ as_of_expr }} < date_add('day', {{ var('sec_availability_lag_days') }}, {{ alias }}.known_to))
{%- endmacro %}

{% macro sec_facts_as_of(as_of_expr, relation=none) %}
{%- set rel = relation if relation is not none else ref('fct_financial_fact') -%}
select f.*
from {{ rel }} as f
where {{ sec_fact_visible('f', as_of_expr) }}
{% endmacro %}

{# Total ordering key for picking one value among candidate versions: use with max_by(value, key).
   Order of preference: latest period end, lowest concept priority, most recently filed version, duration
   closest to 365 days (annual), earliest period start, and finally the value itself, so the choice is
   deterministic. (A few filers report one period end under two period starts, for example Coeur Mining FY2011:
   a full year and a 355 day period filed together.) `p` is a column prefix such as 'f.' or ''. Requires the
   columns period_end, priority, known_from, duration_days, period_start, value. #}
{% macro sec_rank_key(p='') -%}
row(
    date_diff('day', date '1970-01-01', {{ p }}period_end),
    99 - {{ p }}priority,
    date_diff('day', date '1970-01-01', {{ p }}known_from),
    -abs(coalesce({{ p }}duration_days, 365) - 365),
    -date_diff('day', date '1970-01-01', coalesce({{ p }}period_start, date '1970-01-01')),
    {{ p }}value
)
{%- endmacro %}
