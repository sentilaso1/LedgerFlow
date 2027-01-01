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
