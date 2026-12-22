{{ config(alias='treasury_dts_flows') }}

{{ quarantine_contract('treasury_dts_flows', 'treasury_dts_deposits_withdrawals', 'stg_macro__treasury_dts_flows_dq') }}
