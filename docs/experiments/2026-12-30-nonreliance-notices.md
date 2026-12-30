# Experiment: which annual reports will the company itself withdraw?

Method and marks below were written and pushed before any predictor was compared with this outcome. Only the number of notices per year had been counted.
Results are added underneath.

The [first test](2026-12-30-company-restatements.md) asked which companies later show a different profit. That mixes corrected errors with new
accounting rules. This one asks what a reader fears: that the company tells the SEC that investors **should no longer rely** on its published financial
statements (form 8-K, item 4.02). The notices are in the SEC submissions file that the project already loads: 10,205 notices of 5,693
companies up to 2026-12-29.

## What is the same as in the first test

The reports, the figures the model sees, the model and its settings, the yearly retraining, the test years 2016 to 2024, 200 reports a year, and all
three marks with the same numbers. The first test is known, so the marks are not adapted to it.

## What is different, fixed in advance

- **Outcome:** the company files an 8-K or 8-K/A with item 4.02 after the filing day of the 10-K and within two years. The notice can concern that
  report, a quarter, or an earlier year. The data do not say which, but a reader of the report is affected in each case.
- **Unknown outcome:** no notice and no later 10-K within two years. Left out and counted.
- **Left out:** companies whose industry code is 6770 (blank check companies). In 2021 hundreds of them withdrew their figures for one common reason, how
  warrants are booked. Nobody reads their sales or profit, and they would make the result look better or worse for no reason that matters to a reader.
  Shell companies that later merged carry the code of the new business and stay in.
- **One more figure:** the number of the company's item 4.02 notices in the five years up to the filing day.
- **One more simple method to beat:** most such earlier notices, then smallest assets.

## Marks

All must hold. Otherwise nothing is built.

1. The model's lists contain at least 25% more withdrawn reports than those of the best single figure, 2016 to 2024 together.
2. At least 15% of its listings were followed by a notice.
3. It finds more than the best single figure in at least 7 of the 9 years.

---

# Result (computed 2026-12-30, after the text above was pushed in commit `84aa03b`)

**No model: two of three marks failed. Two simple signs do almost as well.**

| Mark | Needed | Measured | |
| --- | --- | --- | --- |
| 1. More withdrawn reports than the best single figure (earlier notices) | at least 25% more | 207 against 173, 20% more | **fail** |
| 2. Listings followed by a notice | at least 15% | 13.9% | **fail** |
| 3. Years with more than the best single figure | at least 7 of 9 | 7 of 9 | pass |

| Method, 200 reports a year, 2016 to 2024 | Withdrawn later | Share of listings with a known outcome |
| --- | ---: | ---: |
| Model | 207 | 13.9% |
| Earlier notices | 173 | 11.2% |
| Latest filing | 169 | 12.7% |
| Smallest assets | 107 | 7.3% |
| Earlier changes to profit | 95 | 5.9% |
| Any report | 1,747 of 43,197 | 4.04% |

## What a reader can take from it

The two signs are published for every annual report in [`ds.annual_report_signs`](../ds/annual_report_signs.md).

The two signs, counted directly. This table was made after the test, to describe it, and passed no mark of its own. 105 days is the longest regular
time for a 10-K: 90 days for the smallest companies and 15 more after a notice of late filing.

| Report from 2016 to 2024 | Reports | Outcome unknown | Withdrawn within two years, of all | Of those with a known outcome |
| --- | ---: | ---: | ---: | ---: |
| Neither sign | 40,531 | 7.1% | 3.0% | 3.2% |
| A notice in the five years before | 4,118 | 11.9% | 8.6% | 9.8% |
| Filed more than 105 days after the year end | 3,094 | 23.6% | 9.2% | 12.1% |
| Both | 597 | 23.3% | 14.9% | 19.4% |

The share of all reports is the safer one to quote. A withdrawal is always seen, while a company that stops filing leaves no outcome, so the last column is too
high.

- Both signs can be looked up on the SEC site in a minute, without a model. The profit, cash flow and balance sheet figures add little on top.
- Most withdrawn reports, 1,197 of 1,747, had neither sign. Without a sign a report is not cleared.
- Even with both signs, at least 4 of 5 were not seen to be withdrawn. The signs say "read the notes", not "the numbers are wrong".
- In 2020 the SEC gave companies more time because of the pandemic, so "late" means less in that year.

8.4% of the reports have an unknown outcome.

Rerun: `python scripts/experiments/nonreliance_notices.py notices.csv`, then `python scripts/experiments/nonreliance.py notices.csv`. The last lines print the table of signs.
