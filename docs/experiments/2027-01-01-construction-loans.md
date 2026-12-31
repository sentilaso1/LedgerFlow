# Does the watchlist model get better when it sees construction loans?

**Result: no. Three of five marks were missed and nothing is added.** The figure is strong on its own in two crises, but a model that looks 12 months ahead gains nothing from it.

Date: 2027-01-01. Everything down to the line "Result" was pushed before any model was trained with the new figures.

## Why

The [replay of 2008](2027-01-01-loan-loss-replay-2008.md) found that construction loans compared with equity point to more failures of 2008 to 2010 than the score of the model does: 163 against 107 of 322, on lists of the same length. The model has 20 figures and none
of them says what kind of loans a bank makes.

**This idea comes from knowing 2008.** A gain in 2008 to 2010 alone would therefore prove little. The marks ask for more than that, but no test on past years can remove this limit. Only the sealed forecasts can.

## Two new figures

Both were named by the US supervisors in their guidance on commercial property lending of December 2006, before the crisis:

- **construction**: construction and land loans, divided by capital
- **property**: construction, apartment and other commercial property loans together, divided by capital

Capital is equity plus loan loss allowance, as in the replay; the guidance uses regulatory capital, which is not available for all years. Where capital is zero or less, the figure is missing. Values come from the report the model
already uses for that day, as the FDIC serves them today, corrections included. Missing stays missing.

Nothing else changes: same 20 figures, settings, seeds, yearly training on closed outcomes only. One run, no search for better settings.

## Marks

Lists of 25 banks per quarter, failures counted as in the backtest (by the year of the list).

1. **More caught in the crisis**: at least 275 of the 509 failed banks of 2007 to 2013. Today 250. Models with useless extra figures gave 235 to 255 in an earlier test, so a smaller gain would be noise.
2. **Not worse in normal times**: at least 43 of the 58 since 2014. Today 44.
3. **Earlier**: the weakest tenth of the list of 2007-12-29 (865 banks) holds at least 163 of the 322 failures up to the end of 2010, as many as the simple order. Today 107.
4. **It is the loans and not chance**: with the two figures exchanged at random among the banks of the same quarter (seeds 1, 2, 3; both figures of a bank move together), mark 1 is lower by at least 20 on average.
5. **The ranking as a whole holds up**: average precision for failure within 12 months over all lists since 2014 is at least 95% of today's.

If all five hold, the model with 22 figures becomes a **second version beside the present one**. The sealed forecasts stay as they are, and both versions are scored on the same outcomes from then on. If any mark is missed, nothing is added, and
these two figures are closed for the years up to 2026.

Reported without a mark: failures caught 2001 to 2006; the weakest tenth of 2006-12-29; whether Washington Mutual, IndyMac, Corus Bank, BankUnited and Colonial Bank were on a list of 25 before they failed, today and with the new figures.

---

# Result (computed 2027-01-01, after the text above was pushed in commit `6306327`)

| Mark | Needed | Result | |
| --- | --- | --- | --- |
| 1. Failed banks caught 2007 to 2013, of 509 | 275 | 250, today 250 | **fail** |
| 2. Since 2014, of 58 | 43 | 44, today 44 | pass |
| 3. Weakest tenth of December 2007, of 322 | 163 | 100, today 107 | **fail** |
| 4. More than with exchanged figures | 20 | 2: the exchanged figures gave 250, 243 and 251 | **fail** |
| 5. Average precision since 2014 | 95% of today's | 95.06% (0.2630 against 0.2767) | pass, barely |

Without a mark: 11 of 24 caught from 2001 to 2006, as today. The weakest tenth of December 2006 held 66 of the 322, against 80. Of the five named banks only BankUnited was on a list of 25 in its last two years, with either model.

## The figure is real, the model has no use for it

Share of the failures within 12 months that sat in the tenth of banks with the most construction loans for their capital:

| Lists of | Share | Chance would give |
| --- | ---: | ---: |
| 1990 to 1993 | 49% | 10% |
| 1994 to 2006 | 12% | 10% |
| 2007 to 2010 | 69% | 10% |
| 2014 to 2025 | 28% | 10% |

It says little in calm years and a lot in both crises. A likely reason why the model does not gain: it is trained to find failures within 12 months. By then the bad loans are already in the report, whatever they were
lent for. Construction loans tell more two or three years ahead, a question this model was never asked. This was not tested
here. **Later the same day it was, and the guess found no support:** [a model for three years](2027-01-01-three-year-list.md) did no better.

## Check

200 random values were compared with the raw files without a difference. An independent agent built the figures and the models for the lists of 2007 to 2009 with its own code and got the same scores, and recounted all five marks. Ranking by its
own construction figure alone gave 163 of 322 again, so the figure had arrived where it should. It noted that "property" counts buildings used by their owners too, which the supervisors' guidance may not; the effect was not tested.

## What happens now

As fixed above, these two figures are closed for this model and the years up to 2026.

Rerun: `python scripts/experiments/construction_loans.py --reports DIR --cache DIR`.
