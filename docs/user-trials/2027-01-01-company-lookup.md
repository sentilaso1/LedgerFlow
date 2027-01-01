# User trial: the company lookup page

Date: 2027-01-01. An AI agent played a finance student who got a link and had ten minutes. It saw only the page, on a desktop and a phone size.
This is a test with an agent, not feedback from a person.

**What it could do.** It found that General Electric first reported a 2017 loss of $5.786 billion and changed it to $8.484 billion a year later, and
both SEC links it opened led to the right filing. Asked whether a changed figure means that a company cheated, it answered no, from the page.

| What misled or slowed it | What changed |
| --- | --- |
| Microsoft's 2017 revenue was shown as never changed. The company had filed $96.6 billion instead of $90.0 billion, under a new tag | "Today" is now searched over all tags. The history lists every value with its tag, and says that tags may measure different things |
| Earnings per share before and after a share split stood side by side without a word | The page names the years still counted in old shares. It asks for two or more years that moved by the same factor while net income stayed |
| A date could not be typed: the page redrew after each key and lost what was half typed | Typing works. A day outside the data is moved to the nearest one, and the page says so |
| Misspelled names, "coca-cola", "BRK.B", "facebook" found nothing; "micro" gave a small company first | Spelling slips and punctuation are allowed, larger companies come first. Facebook and Google lead to the present names |
| A figure the company lacks vanished without a word; a chart opened on an empty year | The page names what it did not find, and opens a year that has a value |
| The share of changed figures had no definition | Counted over the 512,651 figures behind the page: 10.0% differ from what was first filed |
| Ford and Twitter had no cash from operations before 2017 and 2016 | They had filed it under the tag for continuing operations. The dataset now uses that tag when there is no total: company years since 2009 without this figure fell from 11.4% to 2.2% |
| On a phone: no way back from the history to the table, small targets | A link back, larger targets |

Left as it is:

- Other former names (Twitter's old ticker, for example) are not in the published dataset.
- The reason for a change is only in the filing. The page links to it and does not guess.

Before the trial the page's figures were compared with the monthly file of the dataset: 1,205,145 values, 99.87% equal. Most of the others differ
because the page also takes values from quarterly reports and notices, and the monthly file takes annual reports only.
