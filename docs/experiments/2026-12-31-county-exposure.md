# When a bank fails, which counties are hit, and does it matter there?

**Result: both questions just missed their marks. No ranking or map of counties is built.** The numbers are at the end; everything above them was written first.

Written on 2026-12-31, before any result was computed. Only a sample of the branch data had been looked at, to check that counties and amounts are filled in.

## Who would use it, to decide what

A county treasurer, a local business association or a state banking office. They cannot watch 4,200 banks. The decision: is our county one of the few where
the failure of a weak bank would take away a large part of local banking, so that we should talk to the banks and prepare now?

## Data

FDIC Summary of Deposits: every branch of every insured bank with its deposits and county, as of June 30 of each year, 1994 to 2026. Free. The figures of June are public from
about mid-September. Bank scores: `ds.bank_watch_scores`. Failures: `marts.fct_bank_failure`, type FAILURE.

Known weakness: banks may book deposits at a branch where the customer is not. Large banks book billions at the head office. A county share is therefore a share of booked deposits.

## Definitions

- **Share** of a bank in a county: its deposits in branches there on June 30, divided by the deposits of all insured branches there.
- **Hit county**: the banks that failed in the period held together at least 10% of the county's deposits on the June 30 before it.
- Counties are the codes in the data. A county with no deposits in a year is left out.

## Question 1: do the scores point to the counties beforehand?

Every December 29 from 2001 to 2024, with the branch data of June 30 of the same year. Period: the 365 days after.

- **Expected share at risk** of a county = sum over its banks of chance of failing × share. Banks without a score count as 0.
- **Simple way to compare**: the same sum, but the chance of a bank is only the past failure rate of banks with similar equity to assets. Groups: below 2%, 2 to 4, 4 to 6, 6 to 8,
  8 to 10, above 10%. The rates use only quarters whose 12 months were over on that December 29.
- Each year the 100 counties with the highest value are listed. Ties go to the lower county code; a county with value 0 is never listed.
- **Found** = hit counties on the list, all years together, divided by the hit counties that could have been on it (at most 100 per year).

| Mark | Needed |
| --- | --- |
| 1a. Found by the scores | at least 50% |
| 1b. Better than the simple way | at least 5 percentage points more |

Both must hold. Otherwise no ranking of counties is built.

## Question 2: does a county lose bank branches after it was hit?

If a failure only changes the sign on the door, a list of counties has little use.

- **Hit group**: counties hit by failures between July 1 of year Y and June 30 of Y+1, for Y from 1997 to 2022, first time only, with at least 5 branches in June of year Y.
- **Comparison group**: for each of them up to 5 counties of the same state and year, with 5 or more branches and between half and twice as many, where failed banks never held 1% or more
  between July of Y-3 and June of Y+3. Nearest in total deposits first. A hit county without any is left out and counted.
- **Outcome**: percent change in the number of branches of all banks from June of Y to June of Y+3. **Before**: the same from June of Y-3 to June of Y.
- Difference = hit county minus the mean of its comparison counties, averaged over hit counties. Range: 2,000 bootstrap samples that draw whole states.

| Mark | Needed |
| --- | --- |
| 2a. Size | the hit counties lose at least 5 percentage points more |
| 2b. Not chance | the 95% range is below 0 |
| 2c. Not already under way | the difference in the three years before is less than half as large |

All three must hold to say that failures go with a loss of branches. Even then it is not proof of the cause: counties with failing banks also had a worse local economy.

Reported without a mark: the change in deposits, and in concentration (sum of squared bank shares).

## What will be built

| Question 1 | Question 2 | Then |
| --- | --- | --- |
| pass | pass | A table and a map of counties with their expected share at risk, and what happened to hit counties before |
| pass | fail | The same table, with the clear statement that hit counties did not lose more branches |
| fail | any | No ranking. A plain table of who holds which share of a county, for looking up one county |

Public files name no open bank, and no county together with a value from which an open bank could be recognised: in many counties one bank holds most deposits.

## Result, 2026-12-31

33 years, 2,898,836 branches, 3,236 county codes, 619 failures since July 1994. Script: `scripts/experiments/county_exposure.py`.

### Question 1: 47.3%, needed 50%

472 counties were hit, 440 of them could have been on a list.

| | Found | Share |
| --- | ---: | ---: |
| Scores | 208 | 47.3% |
| Past failure rate by equity | 170 | 38.6% |

| Mark | Result | |
| --- | --- | --- |
| 1a. At least 50% | 47.3% | **fail** |
| 1b. At least 5 points better | 8.6 points | pass |

The first two lists of the crisis were the weak ones: 7 of 70 for December 2007 and 33 of 100 for December 2008. The scores learn from past failures, and there had been hardly any for years. Outside the
lists of 2008 to 2011 they found 43 of 122.

### Question 2: 4.4 points, needed 5

285 hit counties in 37 states, with 4.4 comparison counties each on average. 64 more had fewer than 5 branches and 58 had no comparison county.

| Difference to the comparison counties | Three years before | Three years after | 95% range after |
| --- | ---: | ---: | --- |
| Branches of all banks | 0.4 points | -4.4 points | -6.8 to -2.1 |
| Deposits | 0.3 points | -9.3 points | -12.1 to -6.3 |
| Concentration (0 to 10,000) | -75 | 70 | -39 to 204 |

| Mark | Result | |
| --- | --- | --- |
| 2a. At least 5 points more lost | 4.4 | **fail** |
| 2b. Range below 0 | up to -2.1 | pass |
| 2c. Before less than half | 0.4 against 4.4 | pass |

So hit counties did lose more branches than similar ones, and that was not under way before. The loss is smaller than what was fixed as worth acting on: 6.7% of branches in three years, of which about
two thirds go with the failure. In the 89 counties where the failed banks held a quarter or more, the difference was 6.8 points. That group was looked at afterwards and proves nothing;
a new test would need new failures.

Deposits fell behind by 9.3 points. This had no mark. Part of it can be bookkeeping, when the buyer books the deposits elsewhere.

### Check

An independent agent wrote its own version from the rules above and got the same marks: 208 and 170 of 440, and -4.3 points. It found one error in the script: the years in which comparison counties
had to be free of failures ran one year too long. Fixed; the difference went from -4.41 to -4.38. It tried 24 readings of the unclear points of question 2, such as how to measure the nearest
county: -4.6 to -4.3, never 5. Leaving out the territories, or the states whose county codes changed, changes no mark.

### What happens now

As fixed above for this case: no ranking. A plain table of who holds which share of a county's deposits, for looking up one county.
