{{ config(materialized='table') }}

{{ contract_verdict('fdic_financials', 'fdic_financials') }}
