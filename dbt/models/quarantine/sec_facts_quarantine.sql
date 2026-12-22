{{ config(alias='sec_facts') }}

{{ quarantine_contract('sec_facts', 'sec_companyfacts', 'stg_sec__facts_dq', relation=ref('stg_sec__facts_curated')) }}
