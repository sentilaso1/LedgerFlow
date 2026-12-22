{{ config(alias='treasury_dts_operating_cash') }}

{{ quarantine_contract('treasury_dts_operating_cash', 'treasury_dts_operating_cash', 'stg_macro__treasury_dts_operating_cash_dq') }}
