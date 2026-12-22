{# For each company, month end and metric, the value to use: the latest period_end among the versions visible
   that day, ties broken by the metric's concept priority. One row per (cik, as_of_date, metric). #}
-- depends_on: {{ ref('stg_sec__pit_expanded') }}
{{ config(materialized='table', post_hook=sec_chunk_hooks('sec_pit_selected_slice')) }}

{{ sec_pit_selected_slice(0) }}
