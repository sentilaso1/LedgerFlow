# Does the watchlist model get better when it sees construction loans?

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
