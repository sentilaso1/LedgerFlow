{{ config(materialized='table') }}

{{ contract_verdict('fdic_failures', 'fdic_failures') }}
