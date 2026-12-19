{{ config(alias='fdic_history') }}

{{ quarantine_contract('fdic_history', 'fdic_history', 'stg_fdic__history_dq') }}
