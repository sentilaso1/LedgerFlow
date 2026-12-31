# Do local house prices and unemployment show a banking crisis earlier?

**Result: no. Three of five marks were missed by a wide margin and nothing is added.** The numbers are at the end; everything above them was written first.

Written on 2026-12-31, before any model with these figures was trained. Only coverage and the size of revisions had been looked at.

## Why

The [county test](2026-12-31-county-exposure.md) found the scores weakest when the crisis of 2008 began: the list of December 2007 held 7 of 70 hit counties, that of December 2008 held 33 of
100. Many of these banks had lent on real estate. The scores see only the bank's own report.

**This is another look at years that were already tested.** The idea comes from seeing where the scores failed, so a small gain means little. That is why the marks below include a gain that must
be clear, a test with wrong places, and a test with the figures as first published.

## Data, all free

| Figure | Source | Used for a bank |
| --- | --- | --- |
| House price index, all transactions, quarterly, from 1975 | FHFA, 410 metro areas and all states | the metro area (or division) of its head office if it has an index in that quarter, about 56% of banks; otherwise the state |
| Unemployment rate, seasonally adjusted, monthly, from 1976 | State series of the Bureau of Labor Statistics, through FRED | the state |

Date of a figure: the quarter of the bank's report. The scores stand 90 days later; both figures are out by then.

Four new figures per bank and quarter: change of house prices over one year and over five years, unemployment rate, change of the rate over one year. Missing stays missing.

## Method

The model of the watchlist without any change (`ledgerflow/watch/model.py`: 20 figures, five samples, trained again every January on closed outcomes) with the four new figures added. One setting, one
run. Counties are ranked as in the county test: chance × share of deposits, 100 per December 29, 2001 to 2024, hit = failed banks held 10% or more.

## Marks

| Mark | Needed | Today |
| --- | --- | --- |
| 1. Hit counties found, of 440 | at least 230 (52.3%): above the old mark of 50%, and 5 points more than today | 208 |
| 2. Start of the crisis: December 2007 and December 2008 together, of 170 | at least 60 | 40 |
| 3. Calm years: failed banks caught since 2014 with 25 banks a quarter, of 58 | at least 42 | 44 |
| 4. Right places matter: the same model with the places exchanged at random (each state gets the figures of another, metro areas likewise; seeds 1, 2, 3) | the real one finds at least 22 more than the mean of the three | |
| 5. Figures as first published: lists of December 2008 to 2012 | keep at least 90% of what mark 1 found in these lists | |

For mark 5 the state series come from the ALFRED archive as they stood on that December 29. A metro area gets the revision of its state added, because its own old releases are not archived. The trained model stays the
same. December 2007 cannot be checked for house prices if no release that old is archived.

All five must hold. Then the four figures are proposed for the watchlist model as a new version, next to the sealed one, never in its place. Otherwise nothing is added, and house prices and
unemployment are closed for these years.

Reported without a mark: banks caught 2001 to 2013, and the list of December 2007 alone.

## Result, 2026-12-31

Script: `scripts/experiments/local_economy.py`. 1,683,293 bank-quarters; 97% or more have each figure, 54% a metro index. Without the new figures the script gives exactly the scores of the watchlist.

| Mark | Needed | Result | |
| --- | --- | --- | --- |
| 1. Hit counties found, of 440 | 230 | 205, today 208 | **fail** |
| 2. Start of the crisis, of 170 | 60 | 41, today 40 | **fail** |
| 3. Failed banks caught since 2014, of 58 | 42 | 46, today 44 | pass |
| 4. More than with wrong places | 22 more | 4 fewer: the wrong places gave 209, 202 and 217 | **fail** |
| 5. With figures as first published | 90% | 173 against 172 | pass |

Without a mark: from 2007 to 2013 the 25 a quarter caught 236 of 509 failed banks, against 250 today. The list of December 2007 held 6 of 70 hit counties, against 7.

Two more banks since 2014 are no gain: the models with wrong places caught 45, 45 and 46.

### What this does and does not say

House prices do go with failures. Of the 140 banks on the scoring date in December 2008 that failed within a year, 67 were in the fifth of banks whose house prices had fallen most and 12 in the fifth with the best
prices. But the model does not rank better when it is told so. A likely reason is that the bad loans were already in the bank's own report by then. This was not tested.

In December 2007 the falls were still small in most places, and the outcomes the model could learn from ended with 2006.

House prices were later revised downwards: the change over one year that was published at the end of 2008 was 1.9 points better on average than the same change today. Tests that use today's index see a crisis
too clearly. Here it made no difference.

Limits: the place is the head office as listed today, not where the loans were made. Unemployment is by state only.

### Check

Before the result was accepted, 300 random rows were recomputed from the raw files: no difference. An independent agent then built the four figures and the two models for December 2007 and 2008 with its own
code: 40 and 41 of 170 and the same scores. It also recounted 208 and 205 of 440. It did not recompute mark 5. In the exchange of places up to two places kept their own figures by chance; the effect is far too small to matter.

A first run counted the banks of mark 3 by the year of the failure and not by the year of the list, as the backtest does. That gave 43 of 56. The table above uses the backtest's way.

### What happens now

As fixed above, house prices and unemployment are closed for these years.
