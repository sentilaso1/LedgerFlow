# Datasheet: who holds the bank deposits of a county (`marts.fct_county_bank_deposits`)

One row per year, county and bank: the deposits the bank books in branches there, and its share of the county. June 30 of each year, 1994 to 2026.
Source: FDIC Summary of Deposits, every branch of every insured bank.

Read it as `published.fct_county_bank_deposits`: the checked version, open to the `analyst` role. `marts.` is the working copy.

## What it is for

Looking up one county: which banks are there, how much rests on the largest one, how that changed. **It does not say which county is at risk.** A ranking by risk was tested and
[missed its marks](../experiments/2026-12-31-county-exposure.md), so there is none.

| Column | Meaning |
| --- | --- |
| `year` | The figures are of June 30 of this year. They become public around mid-September |
| `county_fips`, `county_name`, `state` | County code as five digits in text (`06085`), name, state. Search by code: many states have a county of the same name |
| `cert`, `bank_name` | FDIC certificate and the name in that year. A bank keeps its certificate when it changes its name |
| `branches` | Offices of the bank in the county, of any type |
| `main_office_here` | The main office of the bank is in this county. **Then read the warning below** |
| `deposits_usd_k`, `county_deposits_usd_k` | Deposits booked there by the bank, and by all banks. Thousands of dollars |
| `deposit_share` | The first divided by the second, 0 to 1. NULL when the county has no deposits |
| `share_rank`, `banks_in_county` | 1 holds the most; number of banks |

## Limits

- **Booked is not the same as local.** A bank decides at which office it books a deposit. Large and online banks book customers from the whole country at one office. A high share
  with `main_office_here` can therefore be mostly money from elsewhere. In June 2022 Silicon Valley Bank booked $150 billion at its main office in Santa Clara.
- Credit unions are not in the data. Where they are strong, the shares of the banks are too high for the local market.
- Insured deposits are not separated from uninsured ones.
- County codes change. Connecticut has new regions from 2023 on, and codes changed in Alaska and Virginia. A county that appears or disappears may be a change of code.
- When banks merge, the deposits move to the certificate of the buyer in the next June.

## Examples

One county in the newest year, largest first:

```sql
select share_rank, bank_name, branches, main_office_here, deposits_usd_k, round(100 * deposit_share, 1) as pct
from iceberg.published.fct_county_bank_deposits
where county_fips = '19153' and year = (select max(year) from iceberg.published.fct_county_bank_deposits)
order by share_rank
limit 10
```

The same county over time: banks, branches, and the share of the largest bank:

```sql
select year, max(banks_in_county) as banks, sum(branches) as branches, round(100 * max(deposit_share), 1) as largest_pct,
       max(county_deposits_usd_k) as deposits_usd_k
from iceberg.published.fct_county_bank_deposits
where county_fips = '19153'
group by year order by year
```

Counties are found by name with `where county_name = 'Polk' and state = 'IA'`.

## Checks

dbt fails when a bank appears twice in a county and year, when the shares of a county do not add up to 1, or when branches or deposits of a year differ from the loaded data.
Loaded 2026-12-31: 2,898,836 branch rows, none rejected, 868,871 rows here, 3,236 county codes.

Load and rebuild with the rest of the bank data: `python -m ledgerflow.quickstart`, or in Airflow the DAG `ledgerflow_fdic`.
