{# Curated SEC facts that pass the contract (built in CIK bucket slices, see macros/sec_chunked.sql). #}
-- depends_on: {{ ref('stg_sec__facts_dq') }}
-- depends_on: {{ ref('stg_sec__facts_curated') }}
{{ config(post_hook=sec_chunk_hooks('sec_facts_silver_slice')) }}

{{ sec_facts_silver_slice(0) }}
