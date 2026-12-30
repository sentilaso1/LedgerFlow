{{ config(alias='fdic_securities') }}

{{ quarantine_contract('fdic_securities', 'fdic_securities', 'stg_fdic__securities_dq') }}
