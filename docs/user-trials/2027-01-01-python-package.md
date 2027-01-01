# User trial: the Python package

Date: 2027-01-01. An AI agent played a data scientist who found the package on GitHub and had about 15 minutes: a fresh environment, the README, and what the package itself says. This is a test with an agent, not feedback from a person.

**What it could do.** From nothing to a first result in under two minutes. It found Apple's net income for 2009 first reported as $5.7 billion and three months later as $8.2 billion, and rightly said that the package does not give the reason.
It ran a small backtest over two days, listed the five bank failures of 2023 with their size, and described the share of Silicon Valley Bank in Santa Clara correctly. Every figure it knew from elsewhere was right.

| What misled or slowed it | What changed |
| --- | --- |
| **`company("XOM")` gave an empty table.** The ticker belongs to a new holding company without a history | An error that names Exxon Mobil Corp and its number |
| **`company("GOOG")` gave the old Google Inc., which ends in 2014**, because the text is a part of its name | A part of a name is no longer enough. The error lists the companies that fit |
| A day before the data start, a year that does not exist, or a day as `02/03/2018` gave empty or wrong results without a word | Errors that say what is there, and only days written as `2018-06-30` |
| The rows of `all_companies` were numbered, so subtracting two days would pair different companies | The index is the company number, and name and ticker are in the table |
| Shell companies with almost no assets filled the top of a ranking by return: for 6% of all companies the return on assets is beyond 1,000% | In the README: set a minimum size. The values are what the companies filed |
| `history` offered figures it never has, and did not say which version `company` uses | Only figures that exist, and a column `used_today` |
| Every error about a county gave the same advice | One message per cause, "Did you mean", and state names are accepted |
| Earnings per share jump at a split; signs differ between companies; the unit of `log10_assets` was not stated | In the README |
| True and false were mixed with empty values of another type | Proper column types |

Left as it is:

- Apple's capital expenditure before 2013 and some figures of Amazon and GE are empty, because the companies used tags this dataset does not read. Empty means not found.
- Impossible ratios of a few banks are in the reports themselves and are not cut off.

Before the trial the package could not be installed at all: git ignored its folder by its name. The CI job that installs it like a user found that.
