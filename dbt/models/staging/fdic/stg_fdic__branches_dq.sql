{{ config(materialized='table') }}

{{ contract_verdict('fdic_branches', 'fdic_branches') }}
