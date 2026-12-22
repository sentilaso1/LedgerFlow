{# One value per fact key (cik, concept, unit, period) and filing day. Transaction time has day resolution, so
   when two filings of the same company filed the same day report different values for the same key, the one
   with the greatest accession number is kept (the later submission of that day). Materialised separately from
   the version logic to keep each Trino window pass small. #}
-- depends_on: {{ ref('sec_facts') }}
{{ config(materialized='table', post_hook=sec_chunk_hooks('sec_fact_days_slice')) }}

{{ sec_fact_days_slice(0) }}
