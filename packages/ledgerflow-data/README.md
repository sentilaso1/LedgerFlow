# ledgerflow-data

**What did investors know on that day?** US company figures with every correction kept, bank reports with what happened next, and who holds the deposits of a county. Free, no account, no key.

```bash
pip install "git+https://github.com/sentilaso1/LedgerFlow#subdirectory=packages/ledgerflow-data"
```

```python
import ledgerflow_data as lf

lf.company("GE", on="2018-06-30").loc["net_income"]   # 2017: a loss of 5.8 billion dollars
lf.company("GE").loc["net_income"]                    # the same year today: 8.5 billion
lf.history("GE", "net_income", 2017)                  # every version, with a link to the filing
```

| Call | What you get | First download |
| --- | --- | ---: |
| `company(name, on=day)` | Annual figures of one company as known at the start of that day, one column per year end | 13 MB |
| `history(name, figure, year)` | All versions of one figure and the days between which each was the known one | 13 MB |
| `all_companies(on=day)` | One row per company at the last month end, for backtests | 22 MB |
| `find_company(text)` | Companies by ticker, number (CIK) or part of the name | 0.4 MB |
| `bank_failures()` | US bank failures since 1934 | 0.2 MB |
| `bank_quarters(columns=..., since=...)` | Bank reports since 1984, 21 figures, and whether the bank failed within 12 months | 226 MB |
| `credit_union_failures()` | Failed credit unions since 2009 with their charter numbers | 20 KB |
| `county(name, state, year)` | Banks in a county on June 30 and their share of the deposits | 4 MB |

Files are downloaded once to `~/.cache/ledgerflow-data` (change it with the environment variable `LEDGERFLOW_DATA_DIR`) and checked against their sha256. A version of this package always reads the same files, so a result can be repeated.
`lf.files()` shows them with their addresses.

## Three rules for a fair backtest

1. Take figures with `all_companies(on=day)` or `company(..., on=day)`. Never take today's figure for a past day: 8.6% of annual figures were changed later.
2. A filing counts from the day after it was filed. The package does this for you.
3. Names, tickers and industries are today's. Do not pick companies by them as if you had known.

## Good to know

- Amounts are in dollars. Bank amounts are in thousands of dollars, as their column names say.
- Empty means not found, never zero. Companies use different tags for the same thing; the column `concept` of `history` names the tag. Two rows with different tags can be different things, for example profit with and without minority interests.
- Company figures start in 2009 and are as the companies filed them, mistakes included.
- `county`: a bank decides at which office it books a deposit. This is not the money of the people who live there.
- No forecast and no rating of an open bank is in these files.

What each column means: [companies](https://huggingface.co/datasets/senti12/us-company-fundamentals-as-known), [banks](https://huggingface.co/datasets/senti12/us-bank-failures-early-warning),
[counties](../../docs/ds/county_bank_deposits.md), [credit unions](../../docs/ds/credit_union_failures.md). Sources: SEC EDGAR, FDIC, NCUA. They did not make or check this package. Not investment advice.
