# Replay of 2008: if borrowers stop paying, which bank runs out of equity first?

Date: 2027-01-01. Everything down to the line "Result" was pushed before any bank was ranked by this method and before any ranking was compared with a failure.

## Why a second method

The [rate and run scenario](2026-12-30-rate-and-run-scenarios.md) explains 2023. It could not replay 2008, because Washington Mutual and IndyMac do not report the bond values it needs. And 2008 was another kind of crisis:
loans went bad, bonds were not the problem. So the question changes from "how many deposits can leave?" to "how much loan loss can this bank bear?".

The author knows how 2008 went, and that construction loans did much of the damage. The loss rates below are therefore taken from the crisis before, which everybody could look up in 2007. The choice to look at loan types at all is
hindsight, and no rule can remove that.

## Method

1. **Loss rates.** For each loan type, net charge-offs of all banks in 1991 plus 1992, each divided by the balances of the same banks at the end of that year. Types: construction, 1-4 family homes, apartments, other commercial
   property, farmland, business, credit cards, other consumer, and the rest. Looked at already: about 6.6% over the two years for construction, 0.4% for homes, 2.8% for commercial property, 8.8% for cards.
2. **Stress loss** of a bank: its balance of each type times the rate.
3. **Breaking point**: how many times that loss the bank can take until equity is down to 2% of assets.
   `(equity + loan loss allowance - 2% of assets) / stress loss`. Lower is weaker. Taxes, new profit and new capital are left out. A bank that is under 2% already gets a value below zero. A bank without loans cannot break this way.
4. **Reports.** Main test: the list date 2007-12-29 with the reports of 2007-09-30. Earlier test: 2006-12-29 with the reports of 2006-09-30. The figures are those the FDIC serves today, corrections included.
5. **Banks**: all in the published watch inputs on that date that report every loan type used. Failures: closings without assistance deals, from the day after the list date to 2010-12-31.

The weakest list is the tenth of the banks with the lowest breaking point.

## Marks

1. **It finds the crisis.** At least 50% of the failures up to the end of 2010 are in the weakest tenth of December 2007.
2. **It is worth the trouble.** It finds at least 10% more of them than the best of four orders that need no scenario, each with a list of the same length: equity to assets, risk-based capital ratio, construction loans divided by equity plus
   allowance, and the published score of the watchlist model on that day.
3. **A year earlier.** At least 40% of the failures of 2008 to 2010 are in the weakest tenth of December 2006.
4. **The losses are real ones.** Among banks that still report at the end of 2010, the rank correlation between the stress loss (as a share of loans, September 2007) and the real net charge-offs of 2008 to 2010 (as a share of the same loans) is at least 0.3.

If all four hold, the breaking point goes into the private report as a second calculator, next to the one for rates and deposits. It flags nobody. If any is missed, nothing is added, and the replay stays on this page.

Reported without a mark: for Washington Mutual, IndyMac, Downey Savings, BankUnited, Corus Bank, Colonial Bank and Integrity Bank, whether each is in the weakest tenth, every miss named; how many banks of the weakest tenth did not fail; and how many
times the losses of 1991 and 1992 the years 2008 to 2010 really brought.
