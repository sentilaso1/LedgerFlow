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

---

# Result (computed 2026-12-30, after the text above was pushed in commit `ca83641`)

**Not adopted: two of three pass marks failed.** The watchlist is unchanged.

| Pass mark | Needed | Measured | |
| --- | --- | --- | --- |
| Rank correlation with disclosed losses | at least 0.5 | 0.31 (39 pairs, 24 companies) | fail |
| Median ratio, estimated to disclosed | 0.5 to 2 | 1.59 | pass |
| Extra failure caught, 2022 to 2024 | at least 1 | First Republic, from 2022-09-28, 215 days ahead | pass |
| Most extra flags in one quarter | at most 25 | 82 (report date 2022-09-30) | fail |

## What it means

- The estimate sees the problem in general: after the rise in rates it puts First Republic's equity at −3.0% of assets
  instead of 5.6%.
- It cannot tell the banks apart well enough. From 2022 to 2024 it flags 102 more banks, of which 2 failed, and one of those (Republic Bank)
  the bond-only check caught later anyway. A reader would have to check about 100 banks to find one new failure.
- It overstates losses in 2022 (median ratio 2.1) more than in 2023 (1.26). A likely reason: three years of average yields
  is too crude for loans that were made or repriced in 2022.
- Signature Bank stays unflagged. Its problem was who its depositors were, which these filings do not show.

Changing durations or limits now, with the answer known, would fit the rule to three failures. A second attempt should tune the estimate only
on disclosed loan values, on more years, and fix new pass marks first.

## Notes on the test itself

- The matching of SEC companies to FDIC banks was widened after a first look: exact names gave 23 usable pairs and a rank correlation of −0.06.
  The rule is now same first word and total loans within −5% to +8%, with four wrong matches removed by hand. Method and
  pass marks did not change, and both versions fail.
- The reference is thin. Most filers use the fair value tag for a small portfolio only, and one company with an implausible 35% loss was kept.
  With disclosed losses between 0 and 20% only (35 pairs) the correlation is 0.35, which also fails.
- Loan maturities are missing for savings institutions before 2012.

Rerun: `python scripts/experiments/hidden_loan_losses.py`.
