# `ds.annual_report_signs`

**Which annual reports to read closely before using the numbers.** One row per 10-K, with two signs known on the filing day and, where it is known,
whether the company later told the SEC that its figures should no longer be relied on (form 8-K, item 4.02).

| Column | Meaning |
| --- | --- |
| `cik`, `fiscal_year_end` | Key |
| `filed_date`, `days_to_filing` | The signs are known from `filed_date` on |
| `has_earlier_notice`, `notices_5y_before` | Sign 1: a notice in the five years up to the filing day |
| `is_late` | Sign 2: filed more than 105 days after the year end, the longest regular time for the smallest companies |
| `sign_count` | 0, 1 or 2 |
| `withdrawn_within_2y`, `withdrawn_on` | Outcome. NULL when the two years are not over, or when no later 10-K came. **Never a feature** |
| `company_name`, `sic_division`, `is_blank_check_company` | From today's SEC company list, not from the filing day |

## How to use it

```sql
-- this year's reports with both signs
select company_name, fiscal_year_end, filed_date, days_to_filing, notices_5y_before
from ds.annual_report_signs
where sign_count = 2 and not is_blank_check_company and filed_date >= date '2026-01-01'
order by filed_date desc;

-- how often such reports were withdrawn
select sign_count, count(*) as reports, count_if(withdrawn_within_2y) as withdrawn,
       round(100.0 * count_if(withdrawn_within_2y) / count(*), 1) as pct
from ds.annual_report_signs
where not is_blank_check_company and filed_date between date '2016-01-01' and date '2024-12-31'
group by 1 order by 1;
```

## What it says, and what it does not

- Reports from 2016 to 2024 with both signs were withdrawn within two years in 14.9% of cases, with neither in 3.0%
  ([test and limits](../experiments/2026-12-30-nonreliance-notices.md)).
- Most withdrawn reports had neither sign. No sign is not a clearance.
- A sign means "read the notes", not "the numbers are wrong", and never "fraud". Do not publish it next to a company's name without that sentence.
- The notice does not say in this data which period it concerns.
- For companies with a later 10-K missing the outcome is NULL. Rates of known outcomes only are too high; divide by all reports.

## Where it comes from

`ingest sec` reads the notices from the submissions archive it has just downloaded, older filing pages included, into `bronze.sec_nonreliance`. They
pass the `sec_nonreliance` contract into silver, and the row counts are reconciled with the archive in every run. The table is published
only when all SEC checks pass.
