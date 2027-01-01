{# SEC facts are ~130M rows in bronze and ~24M after curation. The dedup window, the verdict join and the
   bitemporal version windows each hold their input in memory on a small Trino node, so these models are built
   in sec_chunk_count slices of whole CIK buckets (every key of a company lives in one bucket, so a window
   partitioned by key never spans slices): the first slice is the CREATE TABLE AS of the model, the others are
   INSERTs run as post-hooks. The result is identical to one unsliced query. #}
{% macro sec_chunk_count() %}{{ return(20) }}{% endmacro %}

{# '00', '01', ... the two digit CIK buckets of slice i #}
{% macro sec_chunk_buckets(i) %}
{%- set per = 100 // sec_chunk_count() -%}
{%- set parts = [] -%}
{%- for b in range(i * per, (i + 1) * per) -%}
{%- do parts.append("'" ~ (("0" ~ b)[-2:]) ~ "'") -%}
{%- endfor -%}
{{ parts | join(', ') }}
{%- endmacro %}

{# 'cik_bucket=00', ... the bronze _partition values of slice i #}
{% macro sec_chunk_partitions(i) %}
{%- set per = 100 // sec_chunk_count() -%}
{%- set parts = [] -%}
{%- for b in range(i * per, (i + 1) * per) -%}
{%- do parts.append("'cik_bucket=" ~ (("0" ~ b)[-2:]) ~ "'") -%}
{%- endfor -%}
{{ parts | join(', ') }}
{%- endmacro %}

{# post-hooks: INSERT slices 1..n-1 of the model's slice macro #}
{% macro sec_chunk_hooks(slice_macro) %}
{%- set hooks = [] -%}
{%- for i in range(1, sec_chunk_count()) -%}
{%- do hooks.append("insert into {{ this }} {{ " ~ slice_macro ~ "(" ~ i ~ ") }}") -%}
{%- endfor -%}
{{ return(hooks) }}
{%- endmacro %}

{% macro sec_facts_dq_slice(i) -%}
{{ contract_verdict('sec_facts', 'sec_companyfacts', relation=ref('stg_sec__facts_curated'), chunk=sec_chunk_partitions(i)) }}
{%- endmacro %}

{% macro sec_facts_silver_slice(i) -%}
select
    {{ contract_sec_facts_columns() }},
    _run_id,
    _ingested_at,
    dq_warnings
from (
    {{ stage_contract('sec_facts', 'sec_companyfacts', 'stg_sec__facts_dq', relation=ref('stg_sec__facts_curated'), chunk=sec_chunk_partitions(i)) }}
)
where dq_reason is null
{%- endmacro %}

{# Proxy and information statements (DEF 14A, PRE 14A, DEFM14A, DEF 14C, ...) repeat annual figures in a pay table.
   Many companies tag them in the wrong scale: 10% of these values differ 500 times or more from the value filed
   before, against 0.2% in annual reports. They are not financial statements and never define a version. #}
{% macro sec_is_proxy_form(column) -%}
regexp_like({{ column }}, '^(DEF|PRE)[A-Z]? ?14[AC]')
{%- endmacro %}

{% macro sec_fact_days_slice(i) -%}
select
    cik, concept, taxonomy, unit, period_start, period_end, duration_days,
    filed, value, accn, form, fy, fp, frame
from (
    select
        *,
        row_number() over (
            partition by cik, concept, unit, period_start, period_end, filed
            order by accn desc
        ) as rn
    from {{ ref('sec_facts') }}
    where substr(cik, 9, 2) in ({{ sec_chunk_buckets(i) }})
        and not {{ sec_is_proxy_form('form') }}
)
where rn = 1
{%- endmacro %}

{% macro sec_fct_slice(i) -%}
with marked as (
    select
        *,
        lag(value) over (
            partition by cik, concept, unit, period_start, period_end order by filed
        ) as prev_value
    from {{ ref('stg_sec__fact_days') }}
    where substr(cik, 9, 2) in ({{ sec_chunk_buckets(i) }})
),

changes as (
    select *
    from marked
    where prev_value is null or value <> prev_value
),

versioned as (
    select
        *,
        row_number() over (
            partition by cik, concept, unit, period_start, period_end order by filed
        ) as version_no,
        lead(filed) over (
            partition by cik, concept, unit, period_start, period_end order by filed
        ) as known_to
    from changes
)

select
    lower(to_hex(md5(to_utf8(concat_ws('|', v.cik, v.concept, v.unit,
        coalesce(cast(v.period_start as varchar), ''), cast(v.period_end as varchar),
        cast(v.version_no as varchar)))))) as fact_version_sk,
    v.cik,
    v.concept,
    v.taxonomy,
    c.metric,
    c.priority,
    c.statement,
    v.unit,
    v.period_start,
    v.period_end,
    v.duration_days,
    v.value,
    v.version_no,
    v.version_no > 1 as is_restated,
    v.filed as known_from,
    v.known_to,
    v.accn as first_accn,
    v.form as first_form,
    v.fy,
    v.fp,
    v.frame
from versioned as v
join {{ ref('sec_core_concepts') }} as c
    on c.taxonomy = v.taxonomy and c.concept = v.concept and c.unit = v.unit
{%- endmacro %}

{% macro sec_pit_selected_slice(i) -%}
select
    cik,
    as_of_date,
    metric,
    kind,
    max_by(period_end, k) as period_end,
    max_by(value, k) as value,
    max_by(known_from, k) as known_from
from (
    select
        *,
        {{ sec_rank_key('') }} as k
    from {{ ref('stg_sec__pit_expanded') }}
    where substr(cik, 9, 2) in ({{ sec_chunk_buckets(i) }})
)
group by cik, as_of_date, metric, kind
{%- endmacro %}
