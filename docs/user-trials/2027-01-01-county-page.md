# User trial: the county page

Date: 2027-01-01. An AI agent played a reporter at a small local newspaper who got a link and had ten minutes. It saw only the page, on a desktop and a phone size.
This is a test with an agent, not feedback from a person.

**What it could do.** It wrote two correct sentences about Polk County, Iowa, and saw by itself that one office explains $7.2 billion of the $18 billion rise. Told by its editor that half of the money of the people of
Santa Clara was in Silicon Valley Bank, it answered no, from the page: the share says where money is booked, not whose it is. Asked for the ten counties most at risk, it found that the page gives none.

| What misled or slowed it | What changed |
| --- | --- |
| **The warning about one bank stayed on the screen after going to another county.** Weld County with $3.9 billion was said to have $22.9 billion without a bank that has no office there | It disappears. A style rule had overruled the page; a general rule now prevents that for everything the page hides |
| On a phone a label was printed over the numbers of the failed banks | One block per bank, the label beside its number |
| "San Jose" and "Santa Calra" found nothing | Cities can be searched, with the county they are in, and one or two wrong letters are allowed |
| "Des Moines" led to a county where the city is not | Polk County comes first, "for Des Moines". Names now say County or Parish |
| "Washington" showed 10 counties as if there were no more | The list says how many more there are |
| Hartford "had no bank office" in 2023 | The page says that Connecticut's counties were replaced by regions, and links to them |
| The line about ten years before had no dollars | Deposits and the largest share are there |
| The national figure on closed offices looked like a statement about the county shown | It starts with "What this says about one county: little", counts offices out of 100 and gives the range |
| "It found 47%, we had asked for 50%" meant nothing to a reader | Explained: what was tried, and that the limit was set before the test |

Left as it is:

- Names are written as the FDIC has them, so the same bank can be "Jpmorgan Chase" in one year and "JPMorgan Chase" in the next.
- No dollars corrected for inflation, no figures per resident, no comparison with the state.

The city is the one of the postal address. It can reach into a neighbouring county, so a search may show two or three.

Before the trial every figure was compared with the warehouse by separate SQL: 105,748 pairs of county and year (banks, offices, deposits, largest share, share of the top three) and 2,134 failures of
banks with an office in a county, no difference.
