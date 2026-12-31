# Can a second list see failures two and three years ahead?

**Result: no. All four marks were missed.** A model trained for the years two and three found as many failures there as the present watchlist: 119 against 120. No list is sealed.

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

---

# Result (computed 2027-01-01, after the text above was pushed in commit `9f02416`)

| Mark | Needed | Result | |
| --- | --- | --- | --- |
| 1. Right places, of 2,200 | 220 | 119 (5.4%) | **fail** |
| 2. On the lists of 2005 to 2009 | 125 | 55 | **fail** |
| 3. On the other lists | 73 | 64 | **fail** |
| 4. More than the 12-month model with the same figures | 141.6 | 119 against 118 | **fail** |

Without a mark: the 119 are 99 different banks. Without the two loan figures the model finds 117. On no December list in the three years before their failure were Washington Mutual, Downey, BankUnited, Corus or Colonial Bank among the first 100.
Integrity Bank was first on the list of 2007. IndyMac came to place 340.

## Why the simple order wins in the crisis

Not known. One part of an answer is in what the model could learn from before December 2007. Of the failures one to three years ahead, this share sat in the tenth with the most construction loans (among banks that had any):

| List dates | Share | Failures times lists |
| --- | ---: | ---: |
| 1984 to 1989 | 29% | 13,627 |
| 1990 to 1993 | 37% | 1,915 |
| 1994 to 2003 | 4% | 364 |
| What then happened: December lists 2005 to 2009 | 50% | 878 |

Most of what the model learned came from the 1980s, when the link was there but weaker. It had no way to know that the next crisis would be so much about construction. Whoever orders by construction loans alone does know, because the
choice of that figure comes from hindsight.

The page on [construction loans](2027-01-01-construction-loans.md) guessed that the 12-month horizon was what held the figure back. This result does not support that guess.

## Check

An independent agent trained the models for four of the lists with its own code and got identical scores, and recounted all marks. It found one place where the rules promise more than they do: failures of the first year were to count
"neither for nor against", but 270 of the 2,200 places are taken by them and can hold no hit. Leaving them out and moving others up needs hindsight. Done anyway, it gives 180 (94 and 86), against 173 for the 12-month
model and 178 (145 and 33) for construction loans. Mark 3 would then pass; marks 1, 2 and 4 would still fail.

## What happens now

As fixed above: nothing is sealed, and there are no further tests on the failures of 2008 to 2010 until new outcomes exist. The next ones are the first sealed forecasts, at the end of 2027.

Rerun: `python scripts/experiments/three_year_list.py --cache DIR`, after `construction_loans.py`.
