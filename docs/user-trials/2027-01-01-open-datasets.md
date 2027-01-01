# User trial: the open datasets

Date: 2027-01-01. An AI agent played a data scientist who had only the downloaded folders. This is a test with an agent, not feedback
from a person.

**What it decided.** Banks: usable, no leak found after an active search, and all labels matched its own. Companies: the dates are
right, but the values were not safe. It would not have used them as they were. The files were changed before anything was published.

| What it found | What changed |
| --- | --- |
| Pay tables in proxy statements, tagged 1,000 times too large or small, replaced correct net income as the current value | Fixed in the platform itself: proxy statements no longer define a version, with a dbt test |
| Wrong scales in other filings had no mark | `scale_doubtful` marks figures with versions 500 times apart (7,001 rows) |
| Obvious errors without a flag: negative assets, earnings of millions per share, more cash than assets | Added to `has_implausible_value` |
| A capital ratio of 0 meant "not reported" (all rows before 1990) and looked like a bank without capital | Empty now, and the check refuses zeros |
| The label and the dates came as objects, so the first model failed | Dates are dates; the snippet converts the label |
| "0" as the name of an acquirer, `0531` read as 531, three wrong column texts | Corrected |
| Empty columns reveal the era; subsidiaries repeat the figures of their parent; the tag behind a figure can change | Written under "Know this before you use it" |

Two of its proposals were tried and dropped: comparing assets with liabilities plus equity marked 37,817 rows, mostly blank-check
companies whose figures are right. Some errors remain without a flag, for example total assets of 4.8 trillion dollars at one
mid-sized bank in 2011. The page says so.
