{# num/den * scale as double for model features; NULL when den is 0 or either side is NULL. #}
{% macro ds_ratio(num, den, scale=100) -%}
    case when {{ den }} is null or {{ den }} = 0 or {{ num }} is null then null
        else {{ scale }}e0 * cast({{ num }} as double) / cast({{ den }} as double) end
{%- endmacro %}
