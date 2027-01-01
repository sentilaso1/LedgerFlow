# A capital ratio of zero means "not reported"

Written and committed before the first run. Results are added below the line.

## The error

The FDIC writes 0 for the Tier 1 leverage ratio (`rbc1aaj`) and the total risk-based capital ratio (`rbcrwaj`) when a bank does not
report them. The trial of the open dataset found it. The watchlist model reads these zeros as banks without capital. Among banks with
positive equity the first ratio is 0 in 64,262 reports and the second in 453,401, of 1,683,293. Before 1990 the second is always 0; since
2020 many small banks no longer report it.

## The change

One rule, fixed now: where a ratio is exactly 0 and equity is positive, the model gets an empty value. Nothing else changes: same 20
measures, same settings, same five samples, same yearly retraining. There is no second variant to choose from.

## What is not looked at

There is a promise of no further tests on the failures of 2008 to 2010 until new outcomes exist. This run keeps it: quarters from 2007 to
2009 are not scored, and failures before 2011 in the quarters of 2010 are not counted.

## Marks

This is the correction of an error in the input, not a search for a better model. So the question is whether the corrected list is
**not worse**. All four must hold:

1. Since 2014, a list of 25 finds at least 43 of the 58 failed banks. The list in use finds 44, and its five samples alone find 43 to 46.
2. For failures from 2011 to the end of the 2013 quarters, a list of 25 loses at most 3% of the failed banks, net.
3. Before 2007, a list of 25 finds at most one bank fewer than the list in use.
4. Since 2014, average precision over all bank quarters is at least 90% of the value of the list in use.

Counting is as in the backtest: a bank is found when it is on the list in at least one quarter of its last twelve months.

**If all hold**, the correction goes into the model for the next list, at the end of February 2027, and the public backtest is made again.
**If one fails**, the model stays as it is, and the zeros are described as a known limit.

In both cases the sealed list of 2026-12-29 stays as it is and is scored as it was sealed.

---

## Results

One run, 2 minutes 45 seconds. `python scripts/experiments/unreported_capital_ratios.py`

| Mark | Needed | Measured | |
| --- | --- | --- | --- |
| 1. Since 2014, list of 25 | at least 43 of 58 | 44, as now (one bank gained, one lost) | holds |
| 2. Failures from 2011, quarters to 2013, list of 25 | at most 5 fewer of 185 | 118 instead of 117 | holds |
| 3. Before 2007, list of 25 | at most one fewer | 11 of 24, as now | holds |
| 4. Since 2014, average precision | at least 90% of 0.277 | 0.283 | holds |

| Failed banks found, in use and corrected | List of 10 | 25 | 50 | 100 |
| --- | ---: | ---: | ---: | ---: |
| 2001 to 2006, of 24 | 8, 6 | 11, 11 | 13, 14 | 15, 15 |
| Failures from 2011, quarters to 2013, of 185 | 64, 65 | 117, 118 | 149, 152 | 170, 167 |
| Since 2014, of 58 | 34, 36 | 44, 44 | 47, 47 | 47, 48 |

Average precision fell a little in the two older periods, from 0.051 to 0.044 and from 0.434 to 0.424. Each of the five samples alone finds
43 to 45 since 2014.

**What this says.** The list does not get worse, and it does not get better either: all differences are as small as chance makes them. The
trees had learned to treat a zero as its own case. The reason for the correction is that the number was wrong, not that more failures
are found.

**What would change.** In the newest quarter 21 of 25 and 91 of 100 places are the same banks. Expected failures go from 3.85 to 3.77.

**Decision.** By the rule above the correction goes into the model for the next list. The list sealed on 2026-12-29 stays as it is.

## Adopted on 2027-01-01

The public backtest was made again, as the rule says. It counts all years, also those the marks left out: from 2007 to 2013 a list of 25
finds 248 of 509 failed banks instead of 250, and a list of 100 finds 428 instead of 432. That is no reason to go back. The marks were fixed before, and the
correction stands because the number was wrong.
