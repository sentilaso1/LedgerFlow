# Do local house prices and unemployment show a banking crisis earlier?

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
