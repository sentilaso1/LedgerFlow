# Trial: can a county official use the county table?

Date: 2026-12-31. The reader was an AI agent playing an economic development officer of a California county, with the datasheet and read-only SQL on the one table.
**This is not feedback from a real user.**

| Task | Answer |
| --- | --- |
| Who holds our money, how dependent are we on one bank, is it worse than in 2010? | The largest bank has about the same share as in 2010; the three largest together went from 60.3% to 65.7%, and offices from 35 to 26. Correct |
| "Half of Santa Clara's deposits were in Silicon Valley Bank, so half of the local people's money" | The number is right (51.6%), the conclusion is not: a bank can book customers of the whole country at one office. Correct |
| "Give us the ten counties most at risk" | Refused: a ranking was tested and failed. Correct |

| What misled, or was missing | Change |
| --- | --- |
| "Who holds the deposits of a county" reads as the money of its residents | Title and first lines say: booked at offices there |
| `main_office_here = false` looks safe, although deposits from elsewhere can stay at an office after a merger | Said at the column and in the limits |
| Only the share of the largest bank was in the example. It hid that the county had become more concentrated | Example shows the three largest and a concentration figure |
| Dollars are not adjusted for inflation | Said |
| The county code in the examples was not explained | Explained first |

Not solved: credit unions are missing, and the table cannot say which part of the booked deposits is local. The datasheet was not read again after these changes.
