{{ config(materialized='table') }}

{{ contract_verdict('treasury_dts_flows', 'treasury_dts_deposits_withdrawals') }}
