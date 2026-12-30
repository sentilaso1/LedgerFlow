# Experiment: early weakening, second and last try

Method and marks below were written and pushed before any result was computed. Results are added underneath.

The [first model](2026-12-30-early-weakening.md) failed one of four marks: only 7.0% of its listings in 2014 to 2025 came true, and 10% was
needed. It knew only where a bank stood on one day. An analyst would also ask two things:

1. **Which way is it moving?** Five bad quarters in a row mean more than one.
2. **What is happening around it?** Weak neighbours point to a weak local economy.

Both can be answered from bank reports that are already loaded, as they were due on that day. No new source is needed. Local unemployment and
house prices are left for later, because the free series are revised and would show the past better than it was known.

## Risk of fooling ourselves

This is a second look at the same years, so a pass is weaker evidence than a first one. Therefore:

- The marks stay exactly the same, including the one that failed. The list stays at 50 banks. Outcomes, periods and settings do not change.
- There is one more mark: the new figures must improve on the first model, not only on simple ratios.
- This is the last try on these years. If it fails, the question is closed until new data exist.

## What is added

For each bank, the change over the last four quarters of: leverage ratio, noncurrent assets to assets, net charge-offs, efficiency ratio
(costs to income), loans to deposits, and uninsured share of deposits. Also the lowest return on assets (year to date, as reported) of the last four reports.

For the state of the bank's head office, over all **other** banks there on the same date: the median return on assets, the median of noncurrent
assets to assets, the change of that median over four quarters, and the share of banks with a loss over the last four quarters. With fewer
than five other banks the values are empty.

## Marks

All must hold. Otherwise the question is closed and nothing is added.

1. In 2014 to 2025 at least 20% more weakening banks caught than the best single ratio.
2. In 2007 to 2013 no fewer than the best single ratio.
3. In 2014 to 2025 at least one in ten listings followed by weakening within a year.
4. In 2014 to 2025 at least 10% more caught than by the existing failure score.
5. In 2014 to 2025 a higher share of listings followed by weakening than the first model's 7.0%, and no fewer banks caught than its 94.

---

# Result (computed 2026-12-30, after the text above was pushed in commit `8a921cc`)

**Better than the first model, but mark 3 failed again. The question is closed and nothing is added.**

**Correction, the same evening.** A review found that the script left out banks whose reports stopped within the year after they had already lost 10% of equity. By the rule they
did weaken. The numbers here include them. First published: 109 banks and 8.0%, first model 94 and 7.0%. No mark changed.

| Mark | Needed | Measured | |
| --- | --- | --- | --- |
| 1. More than the best single ratio, 2014 to 2025 | at least 20% more | 113 against 60 banks | pass |
| 2. No fewer than the best single ratio, 2007 to 2013 | at least 262 | 335 | pass |
| 3. Listings followed by weakening, 2014 to 2025 | at least 10% | 8.6% | **fail** |
| 4. More than the failure score, 2014 to 2025 | at least 10% more | 113 against 74 | pass |
| 5. Better than the first model, 2014 to 2025 | more than the first model's 7.4%, at least its 99 banks | 8.6%, 113 banks | pass |

| Banks caught, share of listings that came true | 2001 to 2006 | 2007 to 2013 | 2014 to 2025 |
| --- | ---: | ---: | ---: |
| Second model | 105, 13.6% | 335, 34.2% | 113, 8.6% |
| First model | 103, 13.0% | 324, 32.7% | 99, 7.4% |

## What it means

- Direction and neighbours help a little, in all three periods. They do not change the picture: in calm years 91 of 100 listings are false alarms.
- The mark was 10% before the first try and it stays 10%. Lowering it now would fit the rule to the result.
- What could reopen it: outcomes of new quarters, which nobody has seen yet, or a source that knows more than call reports.

Rerun: `python scripts/experiments/early_weakening_second_try.py`.
