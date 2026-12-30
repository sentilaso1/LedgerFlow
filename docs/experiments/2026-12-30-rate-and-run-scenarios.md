# Scenario: rates rise or deposits leave. Who runs short first?

Method and marks below were written and pushed before any result was computed. Results are added underneath.

The author knew how the 2023 failures happened when writing this, so replaying them is a check of the arithmetic, not proof of foresight.

## Question

A treasurer wants to ask: if interest rates rise by so much, or if so many uninsured deposits leave, which bank has to borrow first, and which
one would have too little equity left? The watchlist cannot answer that, because its model learned from bad loans.

## Method, fixed in advance

For each bank, from its latest public report (90 days after the quarter ends):

- `U` uninsured deposits, `cash` cash and balances at other banks
- `AFS`, `HTM` fair value of bonds available for sale and held to maturity
- `L` losses on held-to-maturity bonds that equity leaves out (amortized cost minus fair value)
- `E` equity, `A` assets

Scenario: rates rise by `r` points and a share `x` of `U` leaves.

1. **Rates.** Bonds lose `D x r` of their value, with one number `D` for all banks. Available-for-sale losses reduce `E` at once.
   Held-to-maturity losses are added to `L`.
2. **Withdrawals.** The bank pays from cash, then sells available-for-sale bonds, then held-to-maturity bonds, all at fair value.
3. **The trap.** When a bank sells held-to-maturity bonds, accounting rules make it recognize the losses on all of them. From that point equity
   is `E - L`.
4. **What is reported**
   - `must borrow`: withdrawals above cash and all bonds, in dollars
   - `short of equity`: held-to-maturity bonds must be sold and equity after that is 2% of assets or less
   - **breaking point**: the share of uninsured deposits that can leave before either happens. It needs no guess about how many leave.

Not modelled, because public data does not show it: credit lines from the Federal Reserve or the Home Loan Banks, bonds already pledged, sales
of loans, new deposits. So "must borrow" is not "fails". Banks that do not report uninsured deposits or bond values are left out and counted.

## Where the numbers come from

- **Default withdrawal: 40% of uninsured deposits.** This is the 30-day rate in the Basel liquidity rule for company deposits that are not insured
  ([Basel Committee, LCR](https://www.bis.org/committees/bcbs/basel-framework/standard/lcr?allChapters=true)). For scale: Silicon Valley Bank lost over $40 billion, about a quarter of its
  deposits, in one day, and expected $100 billion more the next day
  ([Federal Reserve review](https://www.federalreserve.gov/publications/2023-april-svb-key-takeaways.htm)).
- **`D` is measured, not assumed.** It is fitted on 2013, when yields rose: the change in the total loss on all banks' bonds, as a share of their
  value, divided by the change in the 5-year Treasury yield, from 2012-12-31 to 2013-12-31. It is then tested on 2021-12-31 to 2022-09-30,
  which it has not seen.

## Marks

**For the rate step.** The predicted rise in the total bond loss in 2022 is within one third of the real one. If not, the page says so and the rate
control shows the error range.

**For the replay.** Scenario: `r = 0`, `x = 40%`, last public report before the failure. For Silicon Valley Bank, Signature, First Republic,
Washington Mutual and IndyMac, the page states whether the scenario called it, and every miss is named.

**To become a warning on the watchlist, all must hold.** Otherwise it stays a calculator that flags nobody by itself.

1. At least two of the three failures of spring 2023 have a breaking point below 40%.
2. In every quarter of 2022 to 2024, at most 25 banks that are not on the review list have a breaking point below 40%.
3. Banks below 40% failed within 12 months more often than the other assessed banks since 2014, and at least one of the failures was missed by
   both existing checks.

---

# Result (computed 2026-12-30, after the text above was pushed in commit `3a29501`)

**A calculator, not a warning: mark 2 failed clearly, and mark 3 depends on how one counts.** The watchlist flags nobody because of this.

| Mark | Needed | Measured | |
| --- | --- | --- | --- |
| Rate step: predicted rise in bond losses in 2022 | within one third | $522B against $682B real, ratio 0.77 (`D` = 2.98 from 2013) | pass |
| 1. Failures of spring 2023 with a breaking point below 40% | at least 2 of 3 | 3 of 3 | pass |
| 2. Other banks below 40%, not on the review list, per quarter 2022 to 2024 | at most 25 | 152 to 294 | **fail** |
| 3. Fail more often than other banks, since 2014 | higher | by bank 5 of 1,033 (0.48%) against 54 of 6,859 (0.79%); by report 11 of 9,443 (0.12%) against 167 of 242,915 (0.07%) | **unclear** |

| Bank | Last public report | Uninsured deposits | Breaking point | What stops it |
| --- | --- | ---: | ---: | --- |
| Silicon Valley Bank | 2022-09-30 | 87% | 25.5% | equity, once kept bonds are sold |
| Signature | 2022-09-30 | 91% | 39.1% | cash and bonds used up |
| First Republic | 2022-12-31 | 68% | 26.1% | cash and bonds used up |
| Washington Mutual, IndyMac | 2008 | | not assessed | the fair value of bonds held to maturity is not reported |

**Correction, the same evening.** The first version of this page counted banks only, called mark 3 a fail, and the report said that such banks "did not fail more
often than others". A review showed that this is misleading: a bank with one quarter below 40% counted as much as one with fifty quarters above. By report they
failed 1.7 times as often. The rule had not fixed the unit. 9 of the 11 reports are from 2022 and 2023, so it is mostly one episode. The
decision does not change, because mark 2 fails either way.

## What it means

- The arithmetic explains 2023, including Signature and First Republic, which both existing checks missed.
- It does not single them out. Hundreds of banks could not pay 40% of their uninsured deposits from cash and bonds, and nearly all were
  fine. The filings do not show which depositors would leave together, or how much a bank could borrow at short
  notice.
- Signature is called by a hair (39.1% against 40%). With a line of 35% it would be a miss.
- 2008 could not be replayed: neither of the two banks chosen in advance reports what the method needs. They were not replaced by easier cases.
- The rate step was too low in 2022: real losses were 31% larger than predicted. The calculator says so.

Rerun: `python scripts/experiments/rate_and_run_scenarios.py`.
