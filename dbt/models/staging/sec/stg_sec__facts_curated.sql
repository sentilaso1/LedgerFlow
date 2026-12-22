{# Bronze facts of the curated (taxonomy, concept, unit) combinations of the seed sec_core_concepts, materialised
   as a narrow table so that every later step (contract verdict, dedup, quarantine) scans only the curated
   few percent of bronze. Columns keep their bronze names so the generated contract macros apply unchanged. #}
{{ config(materialized='table') }}
select
    b.cik,
    b.taxonomy,
    b.concept,
    b.unit,
    b.start,
    b."end",
    b.val,
    b.accn,
    b.form,
    b.filed,
    b.fy,
    b.fp,
    b.frame,
    b._partition,
    b._run_id,
    b._ingested_at,
    b._source_index,
    b._page,
    b._row_in_page
from {{ source('bronze', 'sec_companyfacts') }} as b
join {{ ref('sec_core_concepts') }} as c
    on c.taxonomy = b.taxonomy
    and c.concept = b.concept
    and c.unit = b.unit
