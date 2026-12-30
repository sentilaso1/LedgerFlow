# `ds.annual_report_signs`

**Which annual reports to read closely before using the numbers.** One row per company and fiscal year end, for 10-K reports filed
within 200 days of the year end. It has two signs known on the filing day and, where it is known, whether the company later told the SEC that its figures should no longer be relied on (form 8-K, item 4.02).

Read it as `published.annual_report_signs`: the checked version, open to the `analyst` role. `ds.` is the working copy.

| Column | Meaning |
| --- | --- |
| `cik`, `fiscal_year_end` | Key |
| `filed_date`, `days_to_filing` | The signs are known from `filed_date` on |
| `has_earlier_notice`, `notices_5y_before` | Sign 1: a notice in the five years up to the filing day |
| `report_url`, `last_notice_before_on`, `last_notice_before_url` | The report and the latest notice before it on sec.gov. Read the notice first: it says what was wrong and which periods. The link is there for a notice of any age; the sign `has_earlier_notice` counts only the last five years |
| `is_late` | Sign 2: filed more than 105 days after the year end, the longest regular time for the smallest companies |
| `sign_count` | 0, 1 or 2 |
| `net_income` | Net income of the fiscal year as first filed, USD |
| `withdrawn_within_2y`, `withdrawn_on`, `withdrawal_url` | Outcome. `true` as soon as a notice is filed, also while the two years are running. `false` only when they are over and a later 10-K came. Otherwise NULL. **Never a feature** |
| `withdrawal_form` | 8-K, or 8-K/A when only an amendment was filed that day. An amendment can concern a notice that is older than the report (47 rows). `withdrawn_within_2y` counts both, as in the test |
| `is_outcome_window_closed` | Whether the two years are over. For a year that is still open, any rate is a floor |
| `company_name`, `sic_division`, `is_blank_check_company` | From today's SEC company list, not from the filing day |

## How to use it

```sql
-- this year's reports with a sign; start with those that have both
select company_name, cik, fiscal_year_end, filed_date, sign_count, days_to_filing, notices_5y_before,
       report_url, last_notice_before_url
from iceberg.published.annual_report_signs
where sign_count > 0 and not is_blank_check_company and filed_date >= date '2026-01-01'
order by sign_count desc, notices_5y_before desc, filed_date desc, cik;

-- how often such reports were withdrawn
select sign_count, count(*) as reports, count_if(withdrawn_within_2y) as withdrawn,
       round(100.0 * count_if(withdrawn_within_2y) / count(*), 1) as pct
from iceberg.published.annual_report_signs
where not is_blank_check_company and filed_date between date '2016-01-01' and date '2024-12-31'
group by 1 order by 1;
```

To compare a recent year with older ones, give every report the same time. This counts notices within one year, for reports that are at least one year old:

```sql
select year(filed_date) as filed_year, count(*) as reports,
       round(100e0 * count_if(withdrawn_on <= date_add('year', 1, filed_date)) / count(*), 2) as pct_within_1y
from iceberg.published.annual_report_signs
where not is_blank_check_company
  and filed_date <= (select date_add('year', -1, max(filed_date)) from iceberg.published.annual_report_signs)
group by 1 order by 1 desc
```

Years before 2012 hold few reports, because structured data were phased in; do not compare them.

## What it says, and what it does not

- Reports from 2016 to 2024 with both signs were withdrawn within two years in 15.0% of cases (89 of 595), with neither in 3.0% (1,196 of 40,522).
  The test page says 14.9% of 597, because it still counted a few filings twice. By filing
  year the rate for both signs ran from 5.7% to 25.9%: the groups are small. It is the rate of a group, not the chance of one company
  ([test and limits](../experiments/2026-12-30-nonreliance-notices.md)).
- Most withdrawn reports had neither sign. No sign is not a clearance.
- A sign means "read the notes", not "the numbers are wrong", and never "fraud". Do not publish it next to a company's name without that sentence.
- The notice does not say in this data which period it concerns.
- **The latest filers are missing.** About 900 reports came more than 200 days after the year end and are not in the table. Years are also missing
  when the net income appeared first in another form, such as a 10-K/A (about 900 years) or a 10-Q (about 500), or was reported under another concept. So a missing company
  says nothing, neither good nor bad: look the filing up.
- When no later 10-K came the outcome is NULL. Dividing by all reports gives a floor (both signs: 15.0%), dividing by known outcomes gives a ceiling (19.6%). Never divide
  by `count(withdrawn_within_2y)` for a year that is still open: only the `true` rows are known, so the answer is near 100%.
- Funds and other special vehicles are in the table. Some blank check companies carry another industry code and are not flagged.

## Where it comes from

`ingest sec` reads the notices from the submissions archive it has just downloaded, older filing pages included, into `bronze.sec_nonreliance`. They
pass the `sec_nonreliance` contract into silver, and the row counts are reconciled with the archive in every run. The table is published
only when all SEC checks pass.
