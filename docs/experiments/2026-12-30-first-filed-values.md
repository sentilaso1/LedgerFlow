# Experiment: how much does the backtest gain from later corrections?

Method and decision rule below were written and pushed before any value was compared. Results are added underneath.

## Question

The backtest reads FDIC values as they stand today. Banks correct their reports, sometimes a year later and often because an examiner told them
to. On the scoring day (90 days after the quarter end) those corrections were not known. Does the list depend on them?

## Is there a free source of first-filed values?

- **FFIEC** (the original collector): no. An accepted correction [replaces](https://cdr.ffiec.gov/CDR/Public/CDRHelp/Managing%20Call%20Reports%201%20(F1PSJ25%20v1).htm)
  the first report, and the bulk files are regenerated monthly to include corrections.
- **Chicago Fed**: partly. It published [one file per quarter](https://www.chicagofed.org/banking/financial-institution-reports/commercial-bank-data-complete-2001-2010)
  and stopped updating them. Each file holds the date it was created. Seven were created 60 to 118 days after the quarter end:

| Quarter end | File created | Days later |
| --- | --- | ---: |
| 2003-03-31 | 2003-07-08 | 99 |
| 2003-06-30 | 2003-09-09 | 71 |
| 2003-09-30 | 2003-12-03 | 64 |
| 2003-12-31 | 2004-03-15 | 75 |
| 2004-03-31 | 2004-07-27 | 118 |
| 2004-06-30 | 2004-09-07 | 69 |
| 2006-03-31 | 2006-05-30 | 60 |

These are early copies: close to what was known on the scoring day, though a correction made in the first weeks is already in them. The other quarters
from 1997 to 2010 were created 172 days to 19 years later and are not used. No free early copy was found for 2014 or later.

## Method, fixed in advance

1. Take the raw amounts behind the model's features from the early copies: assets, equity, deposits, loans, noncurrent assets, past due, other real
   estate, charge-offs, income and expense items, cash, securities, capital ratios. Join by FDIC certificate and quarter.
2. A field is used only if at least 90% of banks have exactly today's value. A lower share means the two sources define the field
   differently, and the difference would not be a correction. Fields that fail are listed and stay at today's value.
3. Rebuild the features from the early amounts. Annualized ratios are scaled by early amount over today's amount.
   Savings institutions filed another report that is not in these files; they stay at today's value.
4. Score those seven quarters with the same models, trained as before. Only the scored rows change.
5. For 2014 and later, where no early copy exists: count the failures still caught when the last report before each failure is ignored.
   Corrections made under pressure from examiners gather in that report. This is a harder test than using first-filed values.

## Decision rule

- **The list does not depend on corrections** if the early and today's top 25 share at least 22 banks on average over the seven quarters, and
  the failures caught in those quarters differ by at most one. The headline then stays, with this result next to it.
- **Otherwise** the headline on the public page and in the README gets the measured loss next to it, in the same sentence.
- Whatever the outcome, the number from step 5 is published. If fewer than 35 of 58 failures are still caught (what the lowest equity screen
  catches with every report), the README says the result depends on the last report.
- Few banks failed in 2003 to 2006, so the seven quarters test the ranking, not the catch rate.

---

# Result (computed 2026-12-30, after the text above was pushed in commit `c7824d7`)

**The ranking barely moves, but the early warning is weaker than the headline suggests.** Both parts of the rule applied: the headline stays,
and the README now says that it depends on the last report.

| Measure | Needed | Measured | |
| --- | --- | --- | --- |
| Top 25 shared, early copies against today | at least 22 on average | 22.3 (20 to 24 by quarter) | met, narrowly |
| Failures caught in the seven quarters | differ by at most 1 | 2 and 2, of 6 | met, but few failures |
| Failures since 2014 caught without the last report | at least 35 of 58 | 33 | not met |

## Corrections in the seven quarters

- All 18 fields passed the 90% check; the lowest, total risk-based capital, matched for 94.2% of banks. So the two sources define them alike.
- 57,627 reports have an early copy. 8.4% differ from today in at least one field.
- **Weak banks correct more.** Among reports in the top 25, 29% differ (145 reports). In the top 100, corrected equity was lower than
  first reported in 85% of cases, against 68% for all banks. *(Looked at after the main result; not planned in advance.)*
- One bank shows the harm. Bank of Ephraim failed in June 2004. For September 2003 it first reported a loss of $185 thousand, later corrected
  to $745 thousand. With today's value it ranks 55; with what was known then, 212.
- For scale: a single model of the five shares 19 to 24 banks with the published top 25. Using early copies moves the list about as
  much as another random sample does.

## Without the last report before failure, since 2014

| Method, 25 banks per quarter | Every report | Last report ignored |
| --- | ---: | ---: |
| Model | 44 | 33 |
| Highest noncurrent assets to equity | 39 | 28 |
| Lowest equity | 35 | 21 |

- The model loses 11 of its 44 catches; four of those only because of the 2013 dates explained below. It keeps its lead over both ratios.
- This is a floor, not an estimate of first-filed results. It also throws away real news that was public in time.
- Eight failures have one report in the window and cannot be caught at all here. Seven of them failed between April and June 2014, and their earlier
  reports carry 2013 dates. Counting those too gives 37. *(Also added afterwards.)*

## What stays unknown

- The seven quarters are from 2003 to 2006, a calm time with six failures. They do not show how corrections behave in a crisis or since 2014.
- Savings institutions are not in the files, so 2 to 7 of each top 25 kept today's values.
- The models were trained on corrected values in both runs.

From now on the question can be answered for real: each sealed list is made from the values of its day.

Rerun: `python scripts/experiments/first_filed_values.py`.
