# Runbook: A New Quarter of Bank Reports

The FDIC publishes a quarter seven to nine weeks after it ends: the third quarter of 2026 was out on 2026-11-19. Every step below was rehearsed on 2027-01-01
([what was found](#rehearsal)). Commands are for Git Bash in the project folder; on Linux and macOS use `bin` instead of `Scripts`.

## The short way

A workflow asks the FDIC every Monday and Thursday. When a new quarter is complete it opens an issue with the deadline and tries the whole path on a fresh machine. Then, on your computer:

```bash
.venv/Scripts/python.exe -m ledgerflow.quarter prepare          # steps 1 and 2, and a preview of the list. Seals nothing
.venv/Scripts/python.exe -m ledgerflow.quarter approve --push   # after reading the preview: step 3 and the first half of step 4
```

`approve` refuses when the code or the data changed since the preview, and commits nothing when the sealed list is not the one you read. The steps below are the same by hand, and what to read when one fails.
What is left to do by hand: the second copy of `reports/watch/sealed/`, the open dataset, and the numbers in step 5.

## 1. Is the quarter out?

```bash
curl -s "https://api.fdic.gov/banks/financials?filters=REPDTE:20261231&fields=CERT&limit=1"
```

`"total":0` means not yet. Expect about 4,250 banks, a little under the quarter before. With clearly fewer, wait some days: the FDIC may still be loading.
The sealing step refuses a quarter with less than 97% of the banks of the one before.

Seal **before the day of the list** (report date plus 90 days, so 2027-03-31 for the reports of 2026-12-31). After that day some outcomes are already known.

## 2. Load, check, publish

```bash
git pull && git status --short          # must print nothing: a seal names the commit that made it
docker compose --env-file .env -f infra/docker-compose.yml --profile core up -d --wait
.venv/Scripts/python.exe -m ledgerflow.quickstart --no-watchlist
```

Nothing is published unless every dbt test passes and the row counts agree with the FDIC. After a failure, fix the cause and run the same command again.

## 3. Seal the list, score the old ones

```bash
.venv/Scripts/python.exe -m ledgerflow.watch run --seal
.venv/Scripts/python.exe -m ledgerflow.watch score
.venv/Scripts/python.exe -m ledgerflow.watch demo
.venv/Scripts/python.exe -m ledgerflow.watch check
```

- `run --seal` works once per quarter. It adds one entry to `docs/watch/forecasts.json` and never touches an older one.
- Copy `reports/watch/sealed/` to a second place. Without these files the list cannot be scored, and they are not in git.
- **Never commit anything from `reports/watch`.** It names banks that are still open.

## 4. Publish

```bash
git diff docs/watch/forecasts.json      # one new entry, the old ones unchanged
git add docs/watch docs/demo && git commit -m "data: bank reports of <quarter>, list sealed" && git push
```

Commit this first and alone, so that the public date of the seal is early and clear. The website follows by itself.

Then the open dataset:

```bash
.venv/Scripts/python.exe -m ledgerflow.opendata build bank-failures --owner duongphamd
.venv-publish/Scripts/hf.exe upload senti12/us-bank-failures-early-warning data/open/bank-failures . --repo-type dataset --exclude dataset-metadata.json
PYTHONUTF8=1 .venv-publish/Scripts/kaggle.exe datasets version -p data/open/bank-failures -m "Bank reports of <quarter>"
```

Then name the new version for the company page and the Python package, and commit it:

```bash
.venv/Scripts/python.exe -m ledgerflow.opendata pin
```

`.venv-publish` is a separate environment with `huggingface_hub` and `kaggle`. If a login has expired, sign in with `hf auth login` or `kaggle auth login`.

## 5. Numbers written by hand

These texts do not update by themselves. Compare them with the new `docs/watch/backtest.json`:

- `README.md`: the answers about the watchlist (44 of 58 failures since 2014)
- `docs/ds/bank_watch.md`: the backtest table and the rates per tier
- `docs/open-data/bank-failures.md` and its notebook

## Rehearsal

Two parts, real data only. Timings are from a laptop with 16 GB.

**Part A: the whole path on the data of 2027-01-01.** The FDIC still had the third quarter of 2026, so nothing should change, and nothing did: the same backtest,
the same lists byte for byte, and the same files of the open dataset.

| Step | Time |
| --- | --- |
| Load from the FDIC (slow that day, 20 to 40 s per page of the history; since then four pages are fetched at a time) | 9 min |
| Build and test 99 models and tests | 2.5 min |
| Compare row counts, publish | 10 s |
| Score all banks since 2001 | 4 min |
| Score the sealed list, replay page, freshness check | 20 s |
| Build the open dataset | 10 s, without the upload |

**Part B: standing on 2026-02-28.** Every later report and failure was hidden, and the reports of 2025-12-31 were the new quarter. It is the same situation as in
February 2027: a new year, a model trained again, and a list whose day is still to come. The list was sealed in a scratch folder, next to a copy of the real one.
Then the failures up to 2026-12-31 were shown: 6 banks had failed after the list, and 5 had been on the review list. The reports are used as they stand today,
with later corrections, so this is a test of the procedure and no extra evidence for the model.

Found and fixed:

| Problem | Fix |
| --- | --- |
| The public page said that one command rebuilds the sealed list. After the model was corrected on 2027-01-01 that was no longer true with the newest code | Each seal names its commit, and the page links to it. An empty machine rebuilt the list of 2026-12-29 with the commit now named there |
| A seal is final, but nothing stopped one on uncommitted code or on a quarter that is only half published | Both are refused |
| Sealed in February, the pages spoke of reports "public by" a day in March, and of a result that was "open" before counting had started | The pages name the days the list is about, and say "not started" |
| The tools for uploading the datasets were in a temporary folder | `.venv-publish`, see above |

Not rehearsed, because it needs data that do not exist yet: a real first load of a new quarter, and a final result of a sealed list (2028-01-29 at the earliest).

**Part C: the two commands, on 2027-01-01.** In a copy of the repository without the seal of 2026-12-29, `prepare` ran from a fresh start of Trino in 8 minutes and `approve` in 4. The sealed list, the previewed one and the kept
copy were the same file, and nothing was pushed. Before the run with this result:

| Problem | Fix |
| --- | --- |
| The first try stopped in the build. Right after Trino has started, one wide scan needs 1.2 to 1.45 GB instead of 0.2 to 0.5, and the limit is 1.4 | The build gets one second try. It was not needed in the run after that. Fewer threads and smaller blocks were tried and did not help enough |
| After a stop in the middle of `approve` the message said that nothing was sealed | It says that the seal may be there, and that running `approve` again goes on with it |

Do not run `approve` twice at the same time: in the rehearsal that happened by accident and made a second commit with the same seal.

## Once a year, in September: the county page

The FDIC publishes the deposits of June 30 around mid-September. After the load of that quarter and `dbt build`:

```bash
python -m ledgerflow.county export   # seconds; writes docs/county/source, about 4 MB
python -m ledgerflow.county build    # to look at it locally
```

Commit `docs/county/source`. The docs workflow makes the files of the page from it.
