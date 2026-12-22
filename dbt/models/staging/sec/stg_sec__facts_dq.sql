{# Contract verdict per curated bronze fact (see macros/sec_chunked.sql for why it is built in slices). #}
-- depends_on: {{ ref('stg_sec__facts_curated') }}
{{ config(materialized='table', post_hook=sec_chunk_hooks('sec_facts_dq_slice')) }}

{{ sec_facts_dq_slice(0) }}
