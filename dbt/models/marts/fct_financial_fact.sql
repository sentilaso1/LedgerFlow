{# Bitemporal fact table of SEC company fundamentals.
   Valid time: the period the value describes, (period_start, period_end); instants have NULL period_start.
   Transaction time: [known_from, known_to) in filing dates. known_from is the first `filed` date at which
   this value was reported for the key (cik, concept, unit, period_start, period_end); known_to is the filed
   date of the next filing that reported a DIFFERENT value for the key (exclusive), NULL while the version
   is current. A later filing repeating the same value (a comparative column) is not a new version.
   version_no counts the versions of a key from 1; is_restated is version_no > 1.
   first_accn / first_form identify the filing that first reported this version. metric and priority come
   from the seed sec_core_concepts (several concepts can map to one metric; lower priority wins).
   Money is USD (not thousands), per-share values USD/shares, share counts shares (column unit). #}
-- depends_on: {{ ref('stg_sec__fact_days') }}
-- depends_on: {{ ref('sec_core_concepts') }}
{{ config(post_hook=sec_chunk_hooks('sec_fct_slice')) }}

{{ sec_fct_slice(0) }}
