# Experiment: which companies will change their reported profit later?

Method and marks below were written and pushed before any predictor was looked at. Only the number of later changes had been counted.
Results are added underneath.

## Five questions first

1. **Who uses it, for what?** An analyst with a pile of new annual reports who can read only some of them closely. The list says where the profit figure
   is most likely to be changed later, so where to read the notes before using the number.
2. **Is there real, free data with enough history?** Yes: SEC XBRL facts, already loaded, with the date on which each value became public. The first
   filed value is kept next to every later one.
3. **How do professionals do it?** Published models of misstatement use accruals (profit without cash), growth of receivables and inventory against sales, size,
   losses, late filing and earlier corrections. The same kind of figures is used here.
4. **What is the simplest alternative?** Sort by one figure: smallest company, latest filing, or most earlier changes.
5. **When do we stop?** At the marks below.

## Definitions, fixed in advance

- **Report:** the first annual net income (`NetIncomeLoss`, 350 to 380 days, US dollars) of a company, filed in a 10-K within 200 days of the end of the year.
- **Changed later:** within two years the company files a different net income for the same year in a 10-K or 10-K/A, and the difference is at
  least 5% of the first value.
- **Left out of "changed", because they look like typing errors, not accounting:** the new value is the old one with the sign turned, or the two differ by a factor of
  1,000 or 1,000,000 (within 1%). Such reports count as not changed. Their number is printed.
- **Unknown outcome:** no change, and no later 10-K within two years. Left out and counted.
- This is a changed number, not fraud and not always an error: a new accounting rule applied to old years also changes it. The filings in this data
  do not say which. Any page that uses the result has to say so.

## Method

- **What the model sees,** only values public on the filing day of that 10-K: size (assets, sales), profit and cash flow to assets, profit
  minus operating cash flow to assets, liabilities to assets, equity below zero, current ratio, receivables, inventory and goodwill to assets, yearly change of sales, assets, receivables and
  inventory, a loss this year and last year, days from the year end to filing, years since the first report in the data, number of earlier changes to net income
  of at least 5% that were public by then, number of missing figures, and the industry division.
- Same type of model and settings as the bank watchlist, five seeds, all reports used for training without sampling. Trained every January on reports whose two years ended before
  that January.
- Tested on filing years 2016 to 2024. Every year each method lists 200 reports. Ties go to the lower company number.
- Compared with: smallest assets, most days to filing, most earlier changes (then smallest assets).

## Marks

All must hold. Otherwise nothing is built.

1. The model's lists contain at least 25% more changed reports than those of the best single figure, 2016 to 2024 together.
2. At least 15% of its listings were changed later.
3. It finds more than the best single figure in at least 7 of the 9 years.

---

# Result (computed 2026-12-30, after the text above was pushed in commit `051de72`)

**All three marks pass, mark 2 by less than one report. Not built yet: this needs a confirmation on new filings.**

| Mark | Needed | Measured | |
| --- | --- | --- | --- |
| 1. More changed reports than the best single figure (latest filing) | at least 25% more | 210 against 109, 93% more | pass |
| 2. Listings changed later | at least 15% | 15.03% (210 of 1,397 with a known outcome) | pass, barely |
| 3. Years with more than the best single figure | at least 7 of 9 | 8 of 9 | pass |

| Method, 200 reports a year, 2016 to 2024 | Changed later | Share of listings with a known outcome |
| --- | ---: | ---: |
| Model | 210 | 15.0% |
| Latest filing | 109 | 8.5% |
| Earlier changes | 104 | 6.4% |
| Smallest assets | 93 | 6.5% |
| Any report | 1,752 of 43,685 | 4.01% |

## Correction, the same evening

The first version of this page said 14.7% and "not built". The script did not follow the rule: it read a table that names only the **first** filing of each
new value. When a changed profit appeared first in a quarterly report or a proxy statement, the 10-K that repeated it was not counted. A review found this, the script
now reads every 10-K and 10-K/A, and 113 changed reports were added, none removed. My own recount had used the same table and could not see it.

The correction follows the rule as it was pushed, but it was made after the first result was known, and it moved the result from just below the mark to just
above it. Both numbers say the same thing: about 15%, give or take 2. A reader should not treat them as different.

## What it means

- A report on the model's list was changed later nearly 4 times as often as an average one. It still finds only 210 of 1,752 changed reports.
- 9.5% of reports have an unknown outcome, and among the listed ones 22%: no later 10-K came within two years. For a reader that may be
  the worse news, and it is not counted here.
- 179 later values looked like typing errors and were not counted.
- The industry is today's, not that of the filing day.

## Next

The reports filed in 2025 were not used here. Their two years end in 2027. If the same model, unchanged, reaches 15% on them, it can be built.
**The lists of 2025 and 2026 were [sealed on 2027-01-01](2027-01-01-company-lists-sealed.md). An early look at 2025 shows the model behind:** 12 changed reports, 11 by the best simple order.

The outcome also mixes corrected errors with new accounting rules applied to old years. A
[second test](2026-12-30-nonreliance-notices.md) uses the notices in which companies withdraw their own figures.

Rerun: `python scripts/experiments/company_restatements.py`.
