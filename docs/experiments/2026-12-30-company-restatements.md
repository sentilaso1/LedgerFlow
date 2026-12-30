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
