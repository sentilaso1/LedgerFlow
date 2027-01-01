# Thirteen ideas that did not work

LedgerFlow has a list of US banks to look at first. Since 2014 it would have caught 44 of the 58 banks that failed. Ideas to make it better, or to answer a question next to it, came easily.
Fifteen of them were tested against marks. Two passed. This page is about the other thirteen, because they took most of the work and taught the most.

All tests were run between 2026-12-30 and 2027-01-01. Nothing here is peer reviewed.

## The one rule

Before any result was computed, the method and the marks were written down and pushed to this repository. The date and the commit are public. A mark is a number that decides: "at least 10% of
the warnings must come true". If it is missed, the idea is not added, however good the rest looks.

That sounds strict. Without it, several of the thirteen would be in the product today: most of them beat something.

## The thirteen

| Idea | What looked good | What it failed on |
| --- | --- | --- |
| [Estimate hidden losses on loans](experiments/2026-12-30-hidden-loan-losses.md) from public maturity data | Saw First Republic 215 days ahead | 82 more banks flagged in one quarter, at most 25 allowed |
| [Warn when depositors could empty a bank](experiments/2026-12-30-rate-and-run-scenarios.md) | Explains all three failures of spring 2023 | 152 to 294 other banks look the same, and nearly all were fine |
| [Find sound banks about to weaken](experiments/2026-12-30-early-weakening.md) | 99 banks found, the best single ratio finds 60 | 7.4% of warnings came true, 10% was needed |
| [The same with trend and neighbours](experiments/2026-12-30-early-weakening-second-try.md) | 113 banks found | 8.6%. The mark stayed where it was |
| [Alert on a sudden jump in rank](experiments/2026-12-30-rank-jumps.md) | 23 alerts a quarter, a bearable number | Banks that jumped failed no more often than their neighbours on the list |
| [Predict which annual reports get withdrawn](experiments/2026-12-30-nonreliance-notices.md) | 207 found, against 173 by the best single sign | 20% better, 25% was needed. Two plain signs do nearly as well |
| [Tie each bank to its listed parent](experiments/2026-12-31-bank-sec-parents.md) | All seven known cases right | In a random sample 26 of 30 were right, 28 were needed |
| [Name the counties a failure will hit](experiments/2026-12-31-county-exposure.md) | 47.3% found, against 38.6% with equity alone | 50% was needed |
| [Add local house prices and unemployment](experiments/2026-12-31-local-economy.md) | House prices do go with failures | The model got no better. With the places mixed up at random it did just as well |
| [Replay 2008 with a loss scenario](experiments/2027-01-01-loan-loss-replay-2008.md) | Ranked the losses on loans well | 144 of 322 failures found. Sorting by construction loans alone found 163 |
| [Give the model the construction loans](experiments/2027-01-01-construction-loans.md) | The strongest single figure in two crises | 250 failures found with it, 250 without |
| [A list for two and three years ahead](experiments/2027-01-01-three-year-list.md) | | 119 right places. The one-year model with the same figures had 118 |
| [Use the recipe on credit unions](experiments/2027-01-01-credit-unions.md) | 55 failures found, the best single ratio finds 44. Even a model that had only seen banks found 48 | 61 of 122 were needed |

## What we take from it

**Explaining a failure is not the same as finding one.** The calculator for deposit runs explains Silicon Valley Bank, Signature and First Republic. It would also have pointed at hundreds of banks that were fine. Anyone who looks
only at the banks that failed will believe such a method works. It has to be tried on all the others too.

**Famous cases are the wrong test.** The links between banks and parents got all seven known cases right. In a random sample the better kinds of link were wrong in 4 of 30, and the weaker kinds mostly wrong. Famous banks have rare names.

**Being better is not enough.** In calm years about four US banks fail in a year. Even a good model then sends mostly false alarms, and a reader stops opening them. "65% better than the best ratio" and "93 of 100 warnings are false" were the same model.

**A true fact can be useless to a model.** House prices and construction loans really do go with failures. The model still gained nothing from them. A likely reason is that one year ahead, the bad loans already show in the bank's own report.
We tested one version of that explanation, a longer horizon, and it found no support.

**Shuffle the new data and try again.** House prices seemed to add two caught banks since 2014. With house prices from the wrong towns, the model gained one or two as well. That check costs a few minutes, and it settled the construction loans as well.

**The last crisis misleads about the next one.** The loss scenario for 2008 was built on 1991, when home loans were safe. Four of the five large banks it missed were home lenders.

**Some failures are not in the reports.** Of the failed credit unions we missed, 25 of 65 looked sound in their last report. No model can find in the figures what the figures do not say.

**The same years wear out.** Four tests in two days looked at the failures of 2008 to 2010. Try often enough and one will pass by luck. So there are no more tests on those years here until new outcomes exist.

## Our own mistakes

Most results were checked again, several of them by an AI agent that wrote its own code from the rules. That found real errors:

- The first count for weakening banks left out banks that had stopped reporting. The result went from 7.0% to 7.4%.
- The page on deposit runs first said that banks with a low breaking point "did not fail more often". Counted by report and not by bank, they failed 1.7 times as often.
- The county test counted some comparison years one year too long. The result moved from 4.41 to 4.38 points.

None of these three changed a decision. A fourth did move a number across its mark, and it is told in the next part. All are written on the pages, next to the first numbers.

## And the two that passed?

[Predicting which companies will change their profit later](experiments/2026-12-30-company-restatements.md) passed all three marks, one of them by less than one report. It had first missed that mark, 14.7% against 15%, until a review found that the script did not follow the written rule; corrected, it was 15.03%. We read both as "about 15%". Then its list for 2025 was
[sealed and counted early](experiments/2027-01-01-company-lists-sealed.md): 12 changed reports, and 11 for the best simple sorting. It is behind, so nothing is built on it. The final count comes in January 2028.

[Treating a capital ratio of zero as "not reported"](experiments/2027-01-01-unreported-capital-ratios.md) passed and is in use. It finds no more failures. It is there because the zero was wrong.

The headline itself got weaker under a check. Take away the last report before each failure, and the list catches [33 of the 58 banks instead of 44](experiments/2026-12-30-first-filed-values.md). After the correction above it is 34.

## What is still open

Past years can no longer settle whether the bank list works. The lists are therefore [sealed before the outcomes are known](https://sentilaso1.github.io/LedgerFlow/bank-watch/track-record.html) and scored a year later. The first result is due at the end of January 2028.
It may well belong on this page.
