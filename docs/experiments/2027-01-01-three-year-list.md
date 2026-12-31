# Can a second list see failures two and three years ahead?

Date: 2027-01-01. Everything down to the line "Result" was pushed before any model was trained for this horizon.

## Why

The watchlist looks 12 months ahead. By then there is little time left to act. The [test of construction loans](2027-01-01-construction-loans.md) suggested that some figures tell more about the years after that. This asks a new question with a model of
its own. The watchlist model and its sealed forecasts are not touched.

**How much a pass would be worth.** This is the fourth test in two days that uses the failures of 2008 to 2010, and the idea comes from the one before it. Whoever tries often enough on the same years passes once by luck. So a pass here
does not make a product. It only earns a sealed trial list that the future can judge.

## Method

- **Question**: which banks fail between day 366 and day 1096 after the list date? Failures in the first 365 days belong to the watchlist and do not count here, neither for nor against. Assisted banks and mergers count as not failed.
- **Model**: the settings, seeds and sampling of the watchlist model. Figures: its 20 plus the two on construction and property loans. Learns from every quarter since 1984. Banks that failed within 365 days of a list date are left out of
  training on that date.
- **No look ahead**: for the lists of a year it learns only from list dates whose 1096 days had ended before January 1 of that year.
- **Lists**: the 100 highest scores each December, 2001 to 2022: 22 lists, 2,200 places. The three years after the last list have ended.
- One run. No search for better settings, list lengths or horizons.

## Already seen

Counted before the marks were set, failures between day 366 and day 1096 on lists of 100:

| Order | Lists of 2005 to 2009 | Other lists, 2001 to 2004 and 2010 to 2022 | All |
| --- | ---: | ---: | ---: |
| Score of the watchlist model | 47 | 73 | 120 |
| Construction loans to capital | **125** | 26 | 151 |
| Property loans to capital | 66 | 45 | 111 |
| Equity to assets | 27 | 53 | 80 |
| Risk-based capital | 24 | 49 | 73 |
| Failures there were | 878 | 223 | 1,101 |

A bank that stands on several lists counts on each of them. No order is good in both kinds of years.

## Marks

1. **Often enough right**: at least 220 of the 2,200 places, 10%. This is the mark that the [early warnings](2026-12-30-early-weakening-second-try.md) had to meet.
2. **In the crisis** as good as the best order there: at least 125 on the lists of 2005 to 2009.
3. **In other years** as good as the best order there: at least 73.
4. **The horizon is what helps**: at least 20% more than the model with the same 22 figures that was trained on 12 months.

If all four hold, one list of 100 for 2026-12-29 is sealed as a trial, kept private, and scored at the end of 2029. It does not enter the review list. If any mark is missed, nothing is sealed, and there are no further tests on the failures of 2008 to 2010
until new outcomes exist.

Reported without a mark: the same model without the two loan figures; hits per year; how many different banks the hits are; the seven banks named in the [replay](2027-01-01-loan-loss-replay-2008.md).
