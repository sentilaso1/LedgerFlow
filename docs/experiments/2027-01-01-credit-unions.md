# Does the way we list banks work for credit unions?

Date: 2027-01-01. Everything above the line "Result" was pushed before any figure of a credit union was joined with a failure. Known at that point: the list of failures with the number per year, the
names of the accounts, and nothing about how failed credit unions looked before.

## Why

Every test on banks uses the same failures again, and [they are worn out](../what-did-not-work.md#what-we-take-from-it). Credit unions are new here. They take deposits and lend like banks, have another regulator (the NCUA)
and other reports, and no model of this project has seen one. If the recipe is right, it should work on them. If it only fits the banks it was built on, this is where it shows.

## Sources

- **Reports**: NCUA call reports, one file per quarter from March 1994 to September 2026, [all public](https://ncua.gov/analysis/credit-union-corporate-call-report-data/quarterly-data). Each file is a picture of its quarter; a few are marked as revised.
  So later corrections are mostly not in it, unlike the bank data.
- **Failures**: the NCUA's [list of conservatorships and liquidations](https://ncua.gov/support-services/conservatorships-liquidations), from January 2009 on. A failure is an *involuntary liquidation* (149) or a *merger with NCUA assistance* (56).
  Conservatorships (72) and voluntary liquidations (3) do not count.

The list has no charter numbers. A failure is linked by name and state to the credit union that stopped reporting around that day; the city decides between several. What is left is looked up by hand, by name and place only. **A failure that
cannot be linked counts as missed for every method.**

## Method

- **List days**: 90 days after each quarter end, as for banks. All federally insured credit unions that reported that quarter and had not failed by the list day. No minimum size.
- **Question**: which of them fail within 365 days after the list day?
- **Figures**: those of the 20 bank figures that credit unions report over the whole time, 13 in all: size, growth in a year, net worth to assets, loans at least 60 days late to loans (banks: 90 days), the same with foreclosed property to assets,
  net charge-offs, foreclosed property to assets, return on assets, its change in a year, return on net worth, interest margin, cost to income, and loans to deposits. No new figure is added for credit unions.
- **Own model**: the class, settings, seeds and sampling of the bank model, unchanged. For the lists of a year it learns only from credit union lists whose 365 days had ended before January 1 of that year.
- **Bank model**: the same 13 figures and settings, trained on banks only, with the same rule for the years. It never sees a credit union.
- **Simple orders**: lowest net worth to assets, most late loans for the net worth, lowest return on assets. The best of the three is chosen afterwards, which favours it.
- **Test**: lists from 2012 on whose 365 days are over. Two full years of lists are the least to learn from. A failure is found if the credit union is among the first 25 on at least one list in the 365 days before it.

## Marks

| | Needed |
| --- | --- |
| 1. The own model finds enough | at least half of the failures |
| 2. It is worth having a model | at least 10% more than the best simple order |
| 3. What was learned on banks carries over | the bank model finds at least as many as the best simple order |

- Marks 1 and 2 pass: the method works outside banks. The backtest is published, and a list for 2027 is sealed.
- Mark 1 passes and mark 2 fails: the best simple order is described as what it is, and no model is published.
- Mark 1 fails: nothing is built.
- Mark 3 stands for itself. It decides nothing about a product.

There is one run. Settings, figures and the length of the list are not changed after it.

**Without a mark**, to be reported in any case: lists of 10, 50 and 100; how many listings came true; the result without credit unions that were already under conservatorship on the list day, because that is public; the two halves of the years.

**How much a pass would be worth.** About a hundred failures, most of them small. Many small credit unions fail because of fraud, which no report shows. So half is a demanding mark.

---

# Result (computed 2027-01-01, after the text above was pushed in commit `8f7128f`)

**No list for credit unions: the first mark failed.** The other two passed. So the recipe does better than the simple orders outside banks too, but it still misses more than half of the failures.

| Mark | Needed | Measured | |
| --- | --- | --- | --- |
| 1. Failures found by the own model, of 122 | 61 | 55 (45%) | **fail** |
| 2. More than the best simple order | 48.4 | 55 against 44 | pass |
| 3. The model trained on banks only | 44 | 48 | pass |

| Failures found, of 122 | List of 10 | 25 | 50 | 100 | Listings that came true (25) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Own model | 34 | 55 | 63 | 71 | 8.1% |
| Bank model, never saw a credit union | 40 | 48 | 58 | 67 | 6.9% |
| Lowest net worth to assets | 36 | 44 | 50 | 56 | 6.3% |
| Most late loans for the net worth | 36 | 44 | 54 | 62 | 6.5% |
| Lowest return on assets | 23 | 38 | 47 | 61 | 4.9% |

56 lists from 2012-03-30 to 2025-12-29, with 4,331 to 7,088 credit unions each.

- By year of failure, the own model found 43 of 99 before 2019 and 12 of 23 from 2019 on.
- Without credit unions that were already under conservatorship on the list day it finds 43, the bank model 36, the best simple order 35.

## What it means

- **Many failures do not show in the reports.** Of the 65 credit unions that were missed and could be linked, 25 looked sound in their last report before the failure: net worth of 7% or more, a profit, and few late loans. The
  reports do not say why they failed. Fraud is the likely reason for some of them; this was not checked case by case.
- **What was learned on banks is not only about banks.** The bank model finds as many as the best ratio or a few more. The lead of 4 is small: with other draws of the same 122 failures it runs from −3 to 11. The lead of the own model is clearer, 11, from 2 to 20.
- **The bank model is ahead on the shortest list**, 40 against 34. It learned from thousands of failures, the own model from about two hundred at first. Nobody asked this question before the run, so it is an observation and no finding.
- The share found is 45%, and by chance alone could be 36% to 53%. So the mark is missed, but the method is not shown to be below it. This is no reason to run it again: the rule was one run.

## Linking the list of failures

Of the 205 failures since 2009, 173 were linked by name and state and 25 by hand. The seven that are left are corporate credit unions, which serve other credit unions and file another report. Two of them fall into the test and count as missed for every method.
The NCUA publishes its list without charter numbers, so the linked list may save somebody else the work: [`credit_union_failures.csv`](../ds/credit_union_failures.csv) ([what is in it](../ds/credit_union_failures.md)).

## Check

9,000 figures of 750 random rows were computed again from the raw files with other code: no difference. The failures found were counted again with plain loops: the same five numbers.

One thing the rules left open: some quarterly files are marked as revised, and the day on which each file became public is not known. The list day is 90 days after the quarter for all of them.

## What happens now

As fixed above, nothing is built, and this model gets no second run on these failures. Rerun: `python scripts/experiments/credit_unions.py test` (about 2 minutes, after downloading 0.9 GB from the NCUA).
