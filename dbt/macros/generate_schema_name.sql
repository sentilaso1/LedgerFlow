{# Use the custom schema name as-is (staging, silver, quarantine, marts) instead of prefixing it with
   the target schema, so model schemas match the lakehouse layout exactly. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
