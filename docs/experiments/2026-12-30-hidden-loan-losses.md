# Experiment: can hidden losses on loans be seen in public data?

Method and pass marks below were written and pushed before any result was computed. Results are added underneath.

## Question

The hidden-loss check ([bank_watch.md](../ds/bank_watch.md)) counts losses on bonds only. It missed First Republic, whose
problem was long fixed-rate loans made when rates were low. Can those losses be estimated from public filings, and does that catch more
failures without filling the list with healthy banks?

## Method, fixed in advance

Loan balances come from FDIC call reports by time to maturity or next repricing: 1-4 family mortgages (`LNRS*`) and all other
loans (`LNOT*`). For each bucket:

    loss = balance x duration x max(0, Treasury yield on the report date - mean yield over the 12 quarter ends before it)

| Bucket | Duration, 1-4 family | Duration, other loans | Treasury tenor |
| --- | ---: | ---: | --- |
| up to 1 year | 0 | 0 | none |
| 1 to 3 years | 1.8 | 1.8 | 2 years |
| 3 to 5 years | 3.5 | 3.5 | 5 years |
| 5 to 15 years | 5.5 | 6.0 | 7 years |
| over 15 years | 7.0 | 9.0 | 10 years |

- The mean over three years stands for the rate at which the loans were made. Gains are not counted, because borrowers refinance when rates fall.
- One set of numbers for every bank. Nothing is fitted to failures.
- The flag keeps its limits: equity minus bond losses minus estimated loan losses is 2% of assets or less, and at least 50% of deposits are uninsured.

## Pass marks

All three must hold. Otherwise the estimate stays out of the product and this page records why.

1. **It measures something real.** Listed banks disclose the fair value of their loans in annual reports. Over fiscal years 2022 and 2023, the
   rank correlation between estimated and disclosed loss (both as a share of loans) is at least 0.5, and the median ratio of
   estimated to disclosed loss is between 0.5 and 2.
2. **It adds a catch.** At least one bank that failed in 2022 to 2024 is flagged that the bond-only check missed.
3. **It stays usable.** It adds at most 25 flagged banks in any quarter.
