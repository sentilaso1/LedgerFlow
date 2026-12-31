# Replay of 2008: if borrowers stop paying, which bank runs out of equity first?

**Result: two of four marks were missed and nothing is added.** A much simpler figure, construction loans compared with equity, found more failures than the scenario did.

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

---

# Result (computed 2027-01-01, after the text above was pushed in commit `67eb634`)

| Mark | Needed | Result | |
| --- | --- | --- | --- |
| 1. Failures up to 2010 in the weakest tenth of December 2007 | 50% | 144 of 322, 44.7% | **fail** |
| 2. More than the best simple order | 180 | 144; construction loans alone found 163 | **fail** |
| 3. The same from December 2006 | 40% | 137 of 316, 43.4% | pass |
| 4. Rank correlation of stress loss and real loss | 0.3 | 0.51 in 7,424 banks | pass |

| Weakest tenth of December 2007, 865 banks, ordered by | Failures 2008 to 2010, of 322 |
| --- | ---: |
| Construction loans divided by equity plus allowance | 163 (50.6%) |
| Breaking point of this scenario | 144 (44.7%) |
| Score of the watchlist model that day | 107 (33.2%) |
| Risk-based capital ratio | 88 (27.3%) |
| Equity to assets | 52 (16.1%) |

None of these lists is a warning: 702 of the 865 banks with the most construction loans did not fail by the end of 2010.

| Bank | Failed | Breaking point | Weakest tenth ends at 3.11 | Loans, September 2007 |
| --- | --- | ---: | --- | --- |
| Integrity Bank | 2008-08-29 | 1.49 | in it | |
| Colonial Bank | 2009-08-14 | 3.04 | in it | |
| Corus Bank | 2009-09-11 | 3.61 | **missed** | 80% construction |
| IndyMac | 2008-07-11 | 6.88 | **missed** | 84% homes |
| Washington Mutual | 2008-09-25 | 7.85 | **missed** | 78% homes |
| BankUnited | 2009-05-21 | 9.55 | **missed** | 90% homes |
| Downey Savings | 2008-11-21 | 25.01 | **missed** | 98% homes |

## What it means

- **The crisis before misleads about the next one.** Home loans lost 0.4% over 1991 and 1992. A scenario built on that calls lenders of home loans safe, and four of the five misses are such lenders.
- Banks that were still there at the end of 2010 lost 2.8 times as much from 2008 to 2010 as the scenario says. That includes loans they took over from other banks.
- The scenario ranks losses well. It is worse at failures than one plain figure.
- **The watchlist model does not see construction loans at all**, and it found 107 failures where that figure alone found 163. This is a finding made on these data, not a tested improvement. A test in the model needs its own marks.

## Two slips in the procedure

- Savings institutions do not report farmland loans on their own, and the rules above would have left them out. This was noticed before computing, and their farmland loans were counted in "the rest". But the push of that change was refused by the
  tooling and the computation ran, so **the change was not public beforehand**. By the first text (`--first-rules`) the verdict is the same: 44.6%, 124 against 145, 45.2% and 0.51.
- For mark 3 the first run also counted failures of 2007. The rule says 2008 to 2010. Corrected: 43.4% instead of 42.9%.

## Check

An independent agent wrote its own code from the rules and got the same numbers, compared 342 raw values with the FDIC's service without a difference, and found the second slip. It read the first text more strictly, leaving savings institutions
out of the loss rates too: 47.5% and 132 against 145, still a miss on both marks.

Rerun: `python scripts/experiments/loan_loss_replay_2008.py --cache DIR`.
