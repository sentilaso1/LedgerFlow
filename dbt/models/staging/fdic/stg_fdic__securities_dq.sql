{{ config(materialized='table') }}

{{ contract_verdict('fdic_securities', 'fdic_securities') }}
