{{ config(materialized='table') }}

{{ contract_verdict('treasury_dts_debt', 'treasury_dts_debt_subject_to_limit') }}
