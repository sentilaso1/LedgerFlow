# How the sealed watchlists will be scored

Written on 2026-12-30, before any outcome of the first sealed list is known. Its window ends on 2027-12-29. The rules below do not
change for a list that is already sealed. If a rule turns out to be wrong, the old result stays public next to the new one.

## Question

The backtest says the list catches 44 of 58 failures. Does a list that was fixed before the outcomes do anything like that?

## What is sealed

`docs/watch/forecasts.json` holds, per quarter, the SHA-256 of two files that stay private because they name operating banks:

- the watchlist (banks to review and to monitor)
- the table of every bank scored, with its chance, rank, equity and bad assets. It is needed to score the misses, the expected count
  and the simple ratios, so it is sealed as well.

A file that does not match its fingerprint is not scored.

## Rules

1. **Window.** A failure counts when the FDIC lists a record of type FAILURE for the certificate with
   `as_of_date < failure date <= as_of_date + 365 days`. This is the definition the model was trained on.
2. **Every failure counts.** A bank that failed but was not scored counts as missed, and is shown as "not scored".
3. **Caught** means on the review list (rank 1 to 25, or flagged by the hidden-loss check). Rank 26 to 100 is shown separately and
   is not counted as caught.
4. **Comparison.** The 25 banks with the lowest equity to assets, and the 25 with the most bad assets to equity, taken from the same
   sealed table. Zero or negative equity counts as 0.01% in the second ratio, as in the backtest. Ties go to the lower certificate.
   The model gets 25 names in this comparison, without the hidden-loss check, so all three have the same number of reviews.
5. **Count.** Expected failures are the sum of the sealed chances, shown with the range that would hold 95% of the time if every chance
   were right and banks failed independently. They do not fail independently, so a real year can fall outside more often.
6. **Open or final.** A quarter is final when the failure data was loaded more than 30 days after the window ended. Until then the page
   shows the failures so far and says that the result is open. No verdict is written for an open quarter.
7. **All quarters together.** A bank counts once. It is caught if it was on the review list of at least one sealed quarter in its last 12
   months, as in the backtest.

## What will be concluded

- **Fewer than 20 failed banks in total:** no conclusion about the model, whatever the numbers look like. At about four failures
  a year this takes several years, unless a crisis comes.
- **20 or more:** if the model does not catch more of them than both simple ratios, the report will say that the simple ratio is
  as good, and will recommend the simple one.
- A year in which the expected range misses the real count is reported as a miss of the count, whatever the ranking did.
