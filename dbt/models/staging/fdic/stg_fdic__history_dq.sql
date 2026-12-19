{{ config(materialized='table') }}

{{ contract_verdict('fdic_history', 'fdic_history') }}
