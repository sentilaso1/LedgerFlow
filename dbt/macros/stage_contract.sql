{# Contract verdict per bronze row: `dq_reason` is NULL for valid rows, the id of the first violated reject
   rule otherwise, or `duplicate_key` for repeated primary keys; `dq_warnings` lists violated warn rules.
   Materialised as a narrow table: the duplicate-key window over the full wide rows (and a join of wide
   rows against a view that contains the window) exceeds a single small Trino node's memory on the
   1.7M-row financials table. The cast and rule SQL comes from the generated macros. #}
{% macro contract_verdict(contract_name, bronze_table, relation=none, chunk=none) %}
{%- set src_rel = relation if relation is not none else source('bronze', bronze_table) -%}
{%- set typed_columns = context['contract_' ~ contract_name ~ '_typed_columns'] -%}
{%- set dq_reason = context['contract_' ~ contract_name ~ '_dq_reason'] -%}
{%- set dq_warnings = context['contract_' ~ contract_name ~ '_dq_warnings'] -%}
{%- set derived = context['contract_' ~ contract_name ~ '_derived_columns']() | trim -%}
{%- set dedup_key = context['contract_' ~ contract_name ~ '_dedup_key'] -%}
{%- set row_key = context['contract_' ~ contract_name ~ '_row_key'] -%}
with typed as (
    select
        {{ typed_columns() }},
        src._ingested_at,
        src._page,
        src._row_in_page,
        {% if chunk %}src._partition,{% endif %}
        {{ row_key('src') }} as _row_key
    from {{ src_rel }} as src
    {% if chunk %}where src._partition in ({{ chunk }}){% endif %}
),

checked as (
    select
        *,
        {% if derived %}{{ derived }},{% endif %}
        {{ dq_reason() }} as contract_reason
    from typed
),

ranked as (
    select
        _row_key,
        {% if chunk %}_partition,{% endif %}
        contract_reason,
        {{ dq_warnings() }} as dq_warnings,
        row_number() over (
            partition by {{ dedup_key() }}
            order by case when contract_reason is null then 0 else 1 end, _ingested_at desc, _page, _row_in_page
        ) as _rn
    from checked
)

select
    _row_key,
    {% if chunk %}_partition,{% endif %}
    dq_warnings,
    case
        when contract_reason is not null then contract_reason
        when _rn > 1 then 'duplicate_key'
    end as dq_reason
from ranked
{% endmacro %}

{# Typed view of a bronze table: every row is kept, with the verdict from contract_verdict attached.
   `chunk` (a SQL list of _partition literals) restricts both sides to some partitions so a very large table
   can be built in several inserts that each fit in Trino memory; the verdict must have been built with the
   same chunking (it then carries _partition). #}
{% macro stage_contract(contract_name, bronze_table, verdict_model, relation=none, chunk=none) %}
{%- set src_rel = relation if relation is not none else source('bronze', bronze_table) -%}
{%- set typed_columns = context['contract_' ~ contract_name ~ '_typed_columns'] -%}
{%- set derived = context['contract_' ~ contract_name ~ '_derived_columns']() | trim -%}
{%- set columns = context['contract_' ~ contract_name ~ '_columns'] -%}
{%- set row_key = context['contract_' ~ contract_name ~ '_row_key'] -%}
with typed as (
    select
        {{ typed_columns() }},
        src._run_id,
        src._ingested_at,
        {{ row_key('src') }} as _row_key
    from {{ src_rel }} as src
    {% if chunk %}where src._partition in ({{ chunk }}){% endif %}
),

checked as (
    select
        *{% if derived %},
        {{ derived }}{% endif %}
    from typed
)

select
    {{ columns() }},
    c._run_id,
    c._ingested_at,
    c._row_key,
    v.dq_warnings,
    v.dq_reason
from checked as c
join {{ ref(verdict_model) }} as v
    on v._row_key = c._row_key
{% if chunk %}where v._partition in ({{ chunk }}){% endif %}
{% endmacro %}

{# `relation` overrides the bronze source (used for the long form built from the wide yield curve). #}
{# Raw bronze string columns of the rows quarantined by stage_contract, plus their reason. #}
{% macro quarantine_contract(contract_name, bronze_table, verdict_model, relation=none) %}
{%- set src_rel = relation if relation is not none else source('bronze', bronze_table) -%}
{%- set row_key = context['contract_' ~ contract_name ~ '_row_key'] -%}
select b.*, s.dq_reason
from {{ src_rel }} as b
join (
    select _row_key, dq_reason from {{ ref(verdict_model) }} where dq_reason is not null
) as s
    on s._row_key = {{ row_key('b') }}
{% endmacro %}

{# Exact percentage num/den as decimal(24,10); NULL when den is 0 or either side is NULL. #}
{% macro pct(num, den) -%}
    cast(100 * cast({{ num }} as decimal(38, 12)) / nullif({{ den }}, 0) as decimal(24, 10))
{%- endmacro %}
