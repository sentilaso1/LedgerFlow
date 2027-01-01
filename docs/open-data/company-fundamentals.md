**What did investors know on that day?** Free company figures usually show the past as it looks today, after corrections. Test an idea on them and you use numbers nobody had. This dataset keeps every version of every annual figure, with the days between which it was the known one.

It matters: 8.6% of annual figures were later changed. Three months after a year ended, revenue growth as known then differs from today's figure by more than one point in 6% of cases.

## Files

{files}

## Start

```python
import pandas as pd

known = pd.read_parquet("fundamentals_as_known.parquet")
known = known[~known["has_implausible_value"]]          # tagging errors of the companies
companies = pd.read_parquet("companies.parquet")
```

To test an idea, join prices on the month end and use only the row of that month. For one figure on any day:

```python
v = pd.read_parquet("annual_figure_versions.parquet")
v = v[~v["scale_doubtful"]]                            # one version is 500 times another
day = pd.Timestamp("2018-06-30")
then = v[(v["known_from"] < day) & (v["known_to"].isna() | (v["known_to"] >= day))]
```

**Example.** In February 2018 General Electric reported a loss of 5.8 billion dollars for 2017. Its report of February 2019 shows 8.5 billion for the same year. Here the rows of 2018 say 5.8. The notebook `company_fundamentals_starter.ipynb` shows this and measures how often it happens.

## What was checked

- Every annual figure in the monthly file, for revenue, net income, operating income, operating cash flow and earnings per share, was looked up again in the versions file. Each is a value that was public on that day.
- The versions of a figure follow each other without gaps or overlaps, and two in a row are never equal.
- No row uses a filing of its own day or later. A filing counts from the day after it was filed.

## Know this before you use it

- **Starts in 2009**, when companies began to file figures that computers can read. At first only the largest: 23 companies in June 2009, about 8,900 by the end of 2012.
- Annual figures and the latest balance sheet only. No quarterly results, no prices, no companies that report under IFRS.
- A changed figure is not always an error. Companies also change past years after selling a business or a change of accounting rules.
- Companies use different tags for the same thing. Revenue is empty in about a third of the rows, often for banks and insurers. Empty means not found, never zero.
- **Figures are as the companies filed them, mistakes included.** Evident errors are flagged, not corrected: `has_implausible_value` in the monthly file, `scale_doubtful` in the versions. Not every error is evident. Look at extreme values before you trust them.
- Pay tables in proxy statements repeat annual figures, often in the wrong scale. They are left out.
- The monthly file takes the best available tag for each figure. When a company changes its tag, net income can move between slightly different definitions, for example with or without minority interests. Use the versions file with one `concept` when that matters.
- **Cash flow comes from two tags.** The total (`NetCashProvidedByUsedInOperatingActivities`) is taken first. Many companies, mostly before 2018, filed only the cash flow of continuing operations (the same name with `ContinuingOperations`), which is then used. It leaves out businesses the company was giving up. In a sample, 9% of the reports with only this tag had such a business. `concept` in the versions file says which one it is. Investing and financing cash flow work the same way.
- Some subsidiaries file the figures of their parent under their own number. Adding up companies counts those twice.
- Name, ticker and industry are today's. Do not use them as if they were known in the past.
- Recent figures look more stable than they are: there was little time to change them.

## Columns

{columns}

## Source and licence

Source: US Securities and Exchange Commission, [EDGAR financial data](https://www.sec.gov/search-filings/edgar-application-programming-interfaces) (`companyfacts.zip` and `submissions.zip`). The SEC allows its public information to be copied and passed on, and asks to be cited. The work added here (linking, labels, checks, texts and notebook) is under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): use it for anything, also commercially, and name the source. The government figures themselves stay free of any condition. The SEC did not make, check or approve this dataset.

Built on {built_on} by [LedgerFlow](https://github.com/sentilaso1/LedgerFlow), where the code and all tests are. Not investment advice.

## Cite

> senti12 (2027). *US Company Fundamentals, As Known on Each Date*. LedgerFlow. https://huggingface.co/datasets/senti12/us-company-fundamentals-as-known
