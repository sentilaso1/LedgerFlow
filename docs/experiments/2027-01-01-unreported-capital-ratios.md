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
