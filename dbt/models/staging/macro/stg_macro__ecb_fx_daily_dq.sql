{{ config(materialized='table') }}

{{ contract_verdict('ecb_fx_daily', 'ecb_fx_daily') }}
