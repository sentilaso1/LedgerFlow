{# Unpivots the wide bronze yield curve (one row per day, one `t_<n>_<unit>` column per maturity) into one
   row per day and maturity, still as strings so the contract does the typing. The maturity columns are read
   from the bronze table, so a maturity added by Treasury later flows through without a code change.
   A maturity that is blank or N/A on a day was not published that day: it produces no row (and is not
   quarantined), every other value, however malformed, is passed on for the contract to judge. #}
{{ config(materialized='view') }}

{% set bronze_rel = source('bronze', 'treasury_yield_curve') %}
{% set tenors = [] %}
{% if execute %}
    {% for col in adapter.get_columns_in_relation(bronze_rel) %}
        {% set m = modules.re.match('^t_(\\d+)(?:_(\\d+))?_(mo|month|yr)$', col.name | lower) %}
        {% if m %}
            {% set whole = m.group(1) %}
            {% set number = whole ~ ('.' ~ m.group(2) if m.group(2) else '') %}
            {% if m.group(3) == 'yr' %}
                {% do tenors.append({'column': col.name, 'label': number ~ ' Yr', 'months': (number | float * 12) | string | replace('.0', '')}) %}
            {% else %}
                {% do tenors.append({'column': col.name, 'label': number ~ ' Mo', 'months': number}) %}
            {% endif %}
        {% endif %}
    {% endfor %}
    {% if tenors | length == 0 %}
        {{ exceptions.raise_compiler_error('bronze.treasury_yield_curve has no t_<n>_<unit> maturity columns') }}
    {% endif %}
{% endif %}

select
    b."date" as "date",
    t.tenor,
    t.tenor_months,
    t.yield_pct,
    b._run_id,
    b._ingested_at,
    b._source_index,
    b._partition,
    b._page,
    b._row_in_page
from {{ bronze_rel }} as b
cross join unnest(array[
    {% for t in tenors %}row('{{ t.label }}', '{{ t.months }}', b."{{ t.column }}"){{ ',' if not loop.last }}
    {% endfor %}{% if not execute %}row('', '', ''){% endif %}
]) as t(tenor, tenor_months, yield_pct)
where nullif(upper(trim(t.yield_pct)), '') is not null
    and upper(trim(t.yield_pct)) <> 'N/A'
