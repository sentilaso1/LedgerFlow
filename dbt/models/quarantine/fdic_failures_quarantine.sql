{{ config(alias='fdic_failures') }}

{{ quarantine_contract('fdic_failures', 'fdic_failures', 'stg_fdic__failures_dq') }}
