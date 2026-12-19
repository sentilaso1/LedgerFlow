{{ config(alias='fdic_institutions') }}

{{ quarantine_contract('fdic_institutions', 'fdic_institutions', 'stg_fdic__institutions_dq') }}
