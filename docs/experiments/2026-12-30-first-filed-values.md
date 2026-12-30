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
