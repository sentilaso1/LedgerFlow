{{ config(materialized='table') }}

{{ contract_verdict('fdic_institutions', 'fdic_institutions') }}
