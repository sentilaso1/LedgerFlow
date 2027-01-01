# Datasheet: bank watchlist (`ds.bank_watch_scores`)

A quarterly list of US banks to review first, with a backtest that shows what the list is worth.
Code: `ledgerflow/watch/`. Public backtest: https://sentilaso1.github.io/LedgerFlow/bank-watch/ Replay of any past quarter: https://sentilaso1.github.io/LedgerFlow/demo/

## Who it is for

Someone with limited time to review banks: a treasurer who places deposits above the insured limit, a credit analyst, a
researcher. It decides the order of reading. It does not decide the outcome of a review.

## Two checks

1. **Failure score.** Gradient boosting on 20 ratios from `ds.bank_failure_features`: capital, asset quality, earnings, funding.
   Trained again every January on rows whose 12-month outcome was already closed. The score is the mean of five models
   with different samples of healthy banks.
2. **Hidden-loss check** (`marts.fct_bank_solvency`). Losses on bonds held to maturity are disclosed but not taken out
   of equity. The check takes them out and flags a bank when the rest is 2% of assets or less and at least half of
   its deposits are uninsured. 2% is the line US rules use for critically undercapitalized banks.

| Tier | Rule | Use |
| --- | --- | --- |
| `review` | rank 1 to 25, or flagged by the hidden-loss check | read the filing this quarter |
| `monitor` | rank 26 to 100 | watch for a rising rank |
| `none` | the rest | no action from this list |

## Backtest (measured 2027-01-01, 100 quarters, 707,075 bank-quarters)

Caught = the bank was on the list in at least one quarter of its last 12 months.

| Period | Failed | Model, 25 banks | Lowest equity | Highest bad assets / equity | Model, 100 banks |
| --- | ---: | ---: | ---: | ---: | ---: |
| 2001 to 2006 | 24 | 11 | 6 | 9 | 15 |
| 2007 to 2013 | 509 | 248 | 243 | 248 | 428 |
| 2014 to 2025 | 58 | 44 | 35 | 39 | 48 |

- One model at a time catches 43 to 45 of the 58, so differences of two or three banks are noise.
- Since 2027-01-01 a capital ratio that a bank did not report counts as missing. The FDIC writes it as 0, and the model had read that as
  a bank without capital. The list did not get better or worse ([test](../experiments/2027-01-01-unreported-capital-ratios.md)). The list
  sealed on 2026-12-29 was made before the correction and is scored as it was sealed.
- Adding the bond losses to the score as an extra feature did not help, so they are a separate check.

## The table

One row per bank and quarter, 2001 to now. It has no published view: the watch job writes it after the FDIC run has published. The roles `data_scientist` and `engineer` can read it.

| Column | Meaning |
| --- | --- |
| `cert`, `as_of_date` | Bank and the day the scores stand for |
| `report_date` | Quarter end of the bank's report behind the score |
| `score` | Estimated chance of failing in the next 12 months, 0 to 1 |
| `score_rank`, `banks_ranked` | 1 is the riskiest, and out of how many |
| `tier` | `review`, `monitor` or `none`, as above |
| `run_risk_flag`, `run_risk_assessable` | Hidden-loss check. `false` never means safe from a run: the check missed Signature and First Republic, and when it is not assessable it says nothing |
| `trained_before` | The model saw only outcomes closed before this day |
| `features_snapshot_id`, `solvency_snapshot_id`, `scored_at` | Which version of the inputs was used, and when |

This quarter's list, and how many failures the model expects on it:

```sql
select count(*) as banks_on_list, round(sum(score), 1) as expected_failures, count_if(run_risk_flag) as hidden_loss_flags
from iceberg.ds.bank_watch_scores
where tier = 'review' and as_of_date = (select max(as_of_date) from iceberg.ds.bank_watch_scores)
```

For an expected number, add up `score`, not a past rate: the rate of a tier changes a lot over time. The sum is rough. From 2014 to 2025 the `review` scores
added up to 160 bank-quarters followed by a failure and there were 122; for 2021 to 2025, 22 against 20. In a crisis it is far too low (see Limits).

How often did each tier fail within 12 months since 2014?

```sql
select s.tier, count(*) as bank_quarters, count(f.cert) as failed_within_12m,
       round(100e0 * count(f.cert) / count(*), 2) as pct
from iceberg.ds.bank_watch_scores s
left join (
    select cert, min(faildate) as faildate from iceberg.marts.fct_bank_failure where restype = 'FAILURE' group by cert
) f on f.cert = s.cert and f.faildate > s.as_of_date and f.faildate <= date_add('month', 12, s.as_of_date)
where s.as_of_date between date '2014-01-01' and date '2025-12-29'
group by s.tier order by pct desc
```

On 2027-01-01 it gives 9.79% for `review` (122 of 1,246), 0.78% for `monitor` (28 of 3,584) and 0.02% for `none` (41 of 256,069). These count bank-quarters: one failed bank
counts once for each quarter of its last year, so they are not numbers of banks, and 9.79% of today's list is not a forecast. The hidden-loss check was designed after the failures of 2023, which helps `review` a little.

## Limits

- **The count lags a crisis.** At the end of 2008 the scores added up to 17 failures and 140 banks failed within a year.
  The ranking held up better than the count.
- **Deposit runs.** The hidden-loss check flagged Silicon Valley Bank and Republic Bank. It missed Signature and First
  Republic. It was designed after those failures. In 2022 it flagged 13 banks, of which 2 failed within 24 months.
- **Negative equity is not a verdict.** Reported equity falls with bond prices; regulatory capital usually leaves those moves out.
  Since 2014, 104 banks had equity of 2% of assets or less with a leverage ratio above 5%: none failed within 12 months. With a
  leverage ratio of 5% or less, 24 of 51 did. The report shows both figures.
- **Losses on loans.** An estimate from public maturity data was tested against pass marks fixed in advance and rejected: it caught
  First Republic but flagged up to 82 more banks in a quarter ([experiment](../experiments/2026-12-30-hidden-loan-losses.md)).
- **Not visible in ratios:** fraud, losses on loans that are not marked to market, depositors from one industry.
- Small banks do not report uninsured deposits, so the second check cannot assess them.
- Filings are used as amended today, not as first filed. Weak banks correct more often, mostly downwards. In seven quarters of 2003 to 2006
  with early copies, the top 25 kept 22.3 banks on average. Since 2014, 34 of 58 failures are still caught when the last report before
  each failure is ignored ([experiment](../experiments/2026-12-30-first-filed-values.md)).
- `standout` lists where a bank is among the worst 5% of its size group. It does not explain the score.
- This is a screening aid. It is not a rating and not investment advice.

## Forward test

`run --seal` stores the SHA-256 of the quarter's list and of the table of all scored banks in `docs/watch/forecasts.json`, once, without
naming a bank, with the commit that made it. Each quarter step by step: [runbook](../runbooks/new-bank-quarter.md). It keeps a copy of both in `reports/watch/sealed/`, which later runs never write to: back that folder up. `score` checks them against the fingerprints and compares them with the failures the FDIC
reports since then, by [rules written before the first outcome](../experiments/2026-12-30-scoring-the-sealed-list.md). It writes the public
[track record](https://sentilaso1.github.io/LedgerFlow/bank-watch/track-record.html), which names failed banks only. Replayed on 48 past
quarters the rules give the backtest's totals.

## What-if calculator

The private report has a search box for one bank, with a calculator: rates rise by so much, so many uninsured deposits leave. It says what the
bank pays from cash, which bonds it has to sell, what that does to equity, and where it breaks. It explains all three failures of spring 2023
but cannot tell them from hundreds of banks that were fine, so it flags nobody
([method and result](../experiments/2026-12-30-rate-and-run-scenarios.md)).

## Run it

The FDIC pipeline must have published first.

```bash
pip install -e ".[watch]"
python -m ledgerflow.watch run --seal     # reports/watch (private, not in git) and docs/watch (public)
python -m ledgerflow.watch score         # sealed lists against the failures since then
python -m ledgerflow.watch demo          # data of the replay page; stops unless it adds up to backtest.json
python -m ledgerflow.watch check          # fails when the scores are older than the published data
```

In Airflow the DAG `ledgerflow_watch` does the same without sealing. The private report names operating banks: share it with care.
