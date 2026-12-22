{{ config(materialized='table') }}

{{ contract_verdict('treasury_yield_curve', 'treasury_yield_curve', relation=ref('stg_macro__yield_curve_long')) }}
