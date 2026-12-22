{{ config(alias='treasury_yield_curve') }}

{{ quarantine_contract('treasury_yield_curve', 'treasury_yield_curve', 'stg_macro__treasury_yield_curve_dq', relation=ref('stg_macro__yield_curve_long')) }}
