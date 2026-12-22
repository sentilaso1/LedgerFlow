{{ config(alias='treasury_dts_debt') }}

{{ quarantine_contract('treasury_dts_debt', 'treasury_dts_debt_subject_to_limit', 'stg_macro__treasury_dts_debt_dq') }}
