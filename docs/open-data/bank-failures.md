**Can you tell from its reports that a bank will fail within a year?** The quarterly reports of US banks since 1984, 24,042 banks in all, each with 20 measures of its health and the answer.

Most bank failure files on the web are a list of failures. The hard part is the rest: linking them to the reports, keeping the banks that did not fail, and making sure no row knows the future. That is done here.

## Files

{files}

## Start

```python
import pandas as pd

banks = pd.read_parquet("bank_quarters.parquet")
train = banks[banks["split"] == "train"]   # before 2006
test = banks[banks["split"] == "test"]     # 2007 to 2013, the crisis
later = banks[banks["split"] == "oot"]     # since 2014, calm years
y = train["failed_within_12m"].astype(bool) # the label is empty only in the split "unlabelled"
```

Label: `failed_within_12m`. Do not use `failure_date`, `assisted_within_12m` or `cert` as features. The notebook `bank_failures_starter.ipynb` trains a first model and shows the usual mistakes.

**A score to beat**, from that notebook, trained only on the years before 2006:

| Split | Ranking | ROC AUC | Average precision | Failed banks among the 50 riskiest of a quarter |
| --- | --- | ---: | ---: | ---: |
| test | boosted trees | 0.970 | 0.439 | 345 of 509 |
| test | lowest equity first | 0.916 | 0.327 | 337 of 509 |
| oot | boosted trees | 0.917 | 0.175 | 46 of 58 |
| oot | lowest equity first | 0.917 | 0.031 | 39 of 58 |

The last column counts a bank once, if it was among the 50 in any quarter of its last year. Sorting by equity is hard to beat by much.

## What was checked

- Every label was worked out a second time from the failure list. All agree.
- No row is dated after the failure of its bank. Each row is dated 90 days after the end of its quarter, when the report is surely public.
- The year 2006 is left out between training and test, because training outcomes reach 365 days ahead.
- Where the outcome is not known yet, the label is empty and not `False`.

## Know this before you use it

- **Figures are as the FDIC shows them today**, with corrections that banks made later. The date of each row is honest, but a few figures may be better than what people saw then.
- A bank that disappeared in a merger counts as not failed, also when the merger was a rescue.
- Failures come in waves: most of the test period is one crisis. Few banks fail in calm years, so small differences there are chance.
- Four rows per failing bank at most: 191 failing rows in `oot` are only 58 banks.
- 485 old failures have no certificate number and cannot be linked to a report.
- What banks report has changed. Payments 30 to 89 days late start in 2001, so they are empty for most of the training rows; risk-based capital starts in 1990 and many small banks stopped reporting it in 2020. An empty ratio tells a model the era, not the health of the bank.
- Ratios are not clipped. Very small or unusual banks have extreme values, such as loans of thousands of times the deposits. Trees cope with that; clip first for a linear model.
- These are measurements, not ratings. Nothing here says that a bank open today is unsafe.

## Columns

{columns}

## Source and licence

Public data of the Federal Deposit Insurance Corporation: [BankFind Suite API](https://api.fdic.gov/banks/docs/), quarterly reports and failures. Works of the US government have no copyright in the United States; the FDIC site has no separate licence text. The work added here (linking, labels, checks, texts and notebook) is under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): use it for anything, also commercially, and name the source. The government figures themselves stay free of any condition. The FDIC did not make, check or approve this dataset.

Built on {built_on} by [LedgerFlow](https://github.com/sentilaso1/LedgerFlow), where the code and all tests are. See it used: [replay any quarter since 2001](https://sentilaso1.github.io/LedgerFlow/demo/).

## Cite

> senti12 (2027). *US Bank Failures: Early Warning, 1984-2026*. LedgerFlow. https://huggingface.co/datasets/senti12/us-bank-failures-early-warning
