# Survey: can a bank be tied to its listed parent and its local economy?

Date: 2026-12-31. This is a look at the data before stage 6 of the plan ("one bank fails, who is affected?"). It tests nothing and has no marks. It answers
the open question of that stage: which free source links the parties?

## What is already loaded

`bronze.fdic_institutions` holds the name of each bank's holding company (`namehcr`), its Federal Reserve number (`rssdhcr`), and the county and metro area of the head
office. None of these reach the clean tables today. The SEC company list has current and former names and tickers.

| Link | Coverage of the 4,190 open banks |
| --- | --- |
| Has a parent name | 84% |
| Parent name fits exactly one company with a ticker | 412 banks, 72% of all bank assets |
| Name fits several listed companies | 10 |
| Banks above $10 billion with one listed parent | 103 of 161 |
| County of the head office | 100% |
| Metro area of the head office | 72% |

Names were compared after removing words such as Inc and Corp and writing out FDIC's short forms. **No match was checked by hand**, so the numbers say what is
possible, not what is right.

## The gap that matters

| Failed bank | Parent in the FDIC data | What a link would have shown |
| --- | --- | --- |
| Silicon Valley Bank | SVB Financial Group | One SEC company, found by name |
| First Republic | none | Nothing by parent name. The bank itself is in the SEC list, without financial data |
| Signature | none | Nothing by parent name. A "Signature Bank Corp" is in the SEC list; whether it is the same bank was not checked |
| Washington Mutual | none | Nothing by parent name. Its parent is in the SEC list under a later name, Maverick Merger Sub 2 |
| IndyMac | none | Nothing by parent name. IndyMac Bancorp is in the SEC list |

Correction, same day: the first version said that no SEC company fits Signature or First Republic. That was not checked: the script had nothing to compare, because the
parent field is empty. Looking the names up directly gave the rows above.

Of the 577 failures since 2001, 422 still carry a parent name and all have a county. For the five best known cases the name is there once. A replay of 2008 or 2023 would need
parents from another source.

## What this means for stage 6

- **Start with counties, not with shares.** Every bank and every failure since 2001 has a county. "How much of a county's banking has its head office in a bank on the
  review list?" can be answered with loaded data.
- Head office is not where the deposits are. For large banks the FDIC's yearly branch data (Summary of Deposits) is needed. It is free and not loaded yet.
- For parents, the Federal Reserve number is a better key than a name. The SEC list does not have it, so a free table that joins the two has to be found first.
- The name match is good enough for a first list to be checked by hand, not for a table that others rely on.

Rerun: `python scripts/experiments/bank_parent_links.py`.
