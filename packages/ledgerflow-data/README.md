# ledgerflow-data

**What did investors know on that day?** US company figures with every correction kept, bank reports with what happened next, and who holds the deposits of a county. Free, no account, no key.

```bash
pip install "git+https://github.com/sentilaso1/LedgerFlow#subdirectory=packages/ledgerflow-data"
```

```python
import ledgerflow_data as lf

lf.company("GE", on="2018-06-30").loc["net_income", "2017-12-31"]   # -5.786 billion, as first reported
lf.company("GE").loc["net_income", "2017-12-31"]                    # -8.484 billion, as it stands today
lf.history("GE", "net_income", 2017)                                # every version, with a link to the filing
```

| Call | What you get | First download |
| --- | --- | ---: |
| `company(name, on=day)` | Annual figures of one company as known at the start of that day, one column per year end | 13 MB |
| `history(name, figure, year)` | All versions of one figure and the days between which each was the known one | 13 MB |
| `all_companies(on=day)` | One row per company at the last month end, for backtests | 22 MB |
| `find_company(text)` | Companies by ticker, number (CIK) or words of the name | 0.4 MB |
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
4. Companies vanish: of those with figures in June 2015, 9% had none a year later. Count them, do not drop them in a join.
5. Set a minimum size. For 6% of the companies of June 2015 the return on assets is beyond 1,000%, up or down. A shell company with assets of 351 dollars has a return on assets of thousands of percent, and that is what it filed.

## Good to know

- Amounts are in dollars. Bank amounts are in thousands of dollars, as their column names say. `log10_assets` of banks is the logarithm of thousands: 6 means a billion.
- **Figures per share are in the shares of their time.** Apple's earnings per share fall from 9.21 (2017) to 2.98 (2018) in a table of 2020, because of a split. Net income is not affected.
- `roa_pct` in `all_companies` divides by the assets at the end of the fiscal year, while `total_assets` is the latest balance sheet, often a later one.
- Signs are as filed: some companies report share repurchases as a negative number, others as a positive one.
- One ticker per company: Alphabet is `GOOGL`. After a reorganisation the ticker can belong to a new company without a history, as with Exxon Mobil; the message then names the old one.
- `company` and `history` have results and cash flows. Balance sheets are in `all_companies`.
- Empty means not found, never zero. Companies use different tags for the same thing; the column `concept` of `history` names the tag. Two rows with different tags can be different things, for example profit with and without minority interests.
- Company figures start in 2009 and are as the companies filed them, mistakes included.
- `county`: a bank decides at which office it books a deposit. This is not the money of the people who live there.
- No forecast and no rating of an open bank is in these files.

What each column means: [companies](https://huggingface.co/datasets/senti12/us-company-fundamentals-as-known), [banks](https://huggingface.co/datasets/senti12/us-bank-failures-early-warning),
[counties](../../docs/ds/county_bank_deposits.md), [credit unions](../../docs/ds/credit_union_failures.md). Sources: SEC EDGAR, FDIC, NCUA. They did not make or check this package. Not investment advice.

The code is under the [MIT license](LICENSE). The company and bank datasets are under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/): name the source when you use them.
