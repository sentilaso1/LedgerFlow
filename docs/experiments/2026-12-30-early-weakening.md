# Experiment: which sound banks will weaken in the next year?

Method and marks below were written and pushed before any result was computed. Results are added underneath.

## Five questions first

1. **Who uses it, for what?** A credit analyst or treasurer who can still act calmly: lower a limit, move money, or ask a question a year before a bank is
   in trouble. The watchlist finds banks that are close to failing, and most of them already look weak.
2. **Is there real, free data with enough history?** Yes: FDIC call reports since 1984, already loaded.
3. **How do professionals do it?** Supervisors use models that predict a rating downgrade or a loss of capital, not only failure, because failures are
   too rare to learn from in calm years. Their ratings are not public, so capital and losses stand in for them here.
4. **What is the simplest alternative?** Sort banks by one ratio: least capital, least income, most bad assets.
5. **When do we stop?** At the marks below.

## Definitions, fixed in advance

- **Sound today:** leverage ratio of 7% or more, and positive net income over the last four quarters.
- **Weakened within a year:** at least one of
  - the leverage ratio is below 5% in any of the next four quarterly reports
  - net loss over the next four quarters of at least 10% of today's equity
  - failure within 365 days of the date the report is public
- A bank whose next four reports are not all there, usually after a merger, and that did not weaken before, has an unknown outcome. It is left out and
  counted.

## Method

- The same 20 figures, the same type of model and settings and the same yearly retraining as the watchlist. Only the outcome to learn changes. A row is used
  for training only when its year has ended before January 1 of the year that is scored. Only banks that are sound today are trained on and
  scored.
- Every quarter each method lists 50 sound banks. Ties go to the lower certificate.
- Compared with: lowest leverage ratio; lowest net income over the last four quarters relative to equity; most bad assets to equity; and the
  existing failure score, limited to the same sound banks.
- **Caught:** a bank that weakened was on the list in at least one quarter from which its weakening was at most a year away. Each bank counts once per
  period. Periods: 2001 to 2006, 2007 to 2013, 2014 to 2025.

## Marks

All must hold. Otherwise the model is not added.

1. In 2014 to 2025 it catches at least 20% more weakening banks than the best single ratio.
2. In 2007 to 2013 it catches no fewer than the best single ratio.
3. In 2014 to 2025 at least one in ten listings was followed by weakening within a year.
4. In 2014 to 2025 it catches at least 10% more than the existing failure score. If not, that score already does the job and no second model is needed.

---

# Result (computed 2026-12-30, after the text above was pushed in commit `03c9032`)

**Not added: mark 3 failed.** The model beats every simple method, but 93 of 100 listings in calm years are false alarms.

**Correction, the same evening.** A review found that the script left out banks whose reports stopped within the year after they had already lost 10% of equity. By the rule they
did weaken. The numbers here include them. First published: 94 banks and 7.0%. No mark changed.

| Mark | Needed | Measured | |
| --- | --- | --- | --- |
| 1. More than the best single ratio, 2014 to 2025 | at least 20% more | 99 against 60 banks, 65% more | pass |
| 2. No fewer than the best single ratio, 2007 to 2013 | at least 262 | 324 | pass |
| 3. Listings followed by weakening, 2014 to 2025 | at least 10% | 7.4% | **fail** |
| 4. More than the failure score, 2014 to 2025 | at least 10% more | 99 against 74, 34% more | pass |

Banks caught with 50 listings per quarter, and the share of listings followed by weakening within a year:

| Method | 2001 to 2006 (534 weakened) | 2007 to 2013 (1,957) | 2014 to 2025 (401) |
| --- | ---: | ---: | ---: |
| New model | 103, 13.0% | 324, 32.7% | 99, 7.4% |
| Existing failure score | 62, 6.7% | 279, 28.4% | 74, 5.8% |
| Most bad assets | 48, 6.3% | 262, 28.6% | 60, 4.8% |
| Least income | 41, 3.6% | 114, 9.1% | 56, 2.9% |
| Least capital | 11, 1.0% | 46, 3.8% | 23, 1.4% |

## What it means

- There is a signal. In 2014 to 2025 a sound bank weakened after 0.46% of reports, so a listing is about 16 times as likely as an average one.
- It is not enough to act on. The list misses three of four banks that weaken, and names 873 different banks to catch 99.
- Weakening here mostly means a loss: 387 of the 401 banks lost at least 10% of equity, 22 fell below 5% capital and 14 failed. One bank
  can be in more than one group.
- The existing failure score already finds much of it among sound banks, without being trained for it.
- 3.5% of the reports in 2014 to 2025 have an unknown outcome and are left out.

The outcomes of 6,000 random reports were recalculated one by one with separate code before the correction: no differences. That check had copied the same reading of the rule, so it could not find
the error.

Rerun: `python scripts/experiments/early_weakening.py`.
