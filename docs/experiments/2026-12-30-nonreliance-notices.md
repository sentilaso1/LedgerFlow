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
