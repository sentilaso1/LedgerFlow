# Which SEC company stands behind a bank?

**Result: no table is published.** Both versions missed a mark. In version 2, 26 of 30 links by tax number and 26 of 30 by name were right, and 28 were needed. The two weaker ways were mostly wrong.

Date: 2026-12-31. The rules and marks below were pushed before the links were built and before any link was checked by hand.

## Why

A bank's own report says nothing about its parent. The parent's annual report at the SEC often does: going concern doubts, late filings, restated numbers. Until now the two sides had no
common key here, and [names alone](2026-12-31-bank-parent-links.md) missed many cases.

## Sources

- **National Information Center (FFIEC)**, bulk files of 2026-12-31: institutions (active and closed) and relationships. They give each company's Federal Reserve number, name, state, tax number
  and who controlled whom from which day to which day. The site asks for a CAPTCHA, so a person downloads the three files by hand.
- **SEC submissions archive** of 2026-12-29: tax number, names, former names, addresses, and the date of every annual report.
- **FDIC institutions**: joins the certificate number to the Federal Reserve number.

## Rules

1. The owners of a bank on a day are found by following direct relationships with control that were in force on that day, upwards, to the top. The bank itself is included.
2. Only SEC filers with at least one annual report (10-K family, amendments not counted) can be linked. Securitisation trusts (industry code 6189) cannot.
3. A company is linked to a filer when one of these holds:
   - **tax number**: both tax numbers are equal, and the names are equal after cleaning or share a word that is not a common banking word;
   - **name**: the cleaned name equals a present or former name of the filer, the state is the same, and exactly one filer fits.
4. A link holds only while the filer reported: from 365 days before its first annual report to 548 days after its last.
5. On a given day the bank gets the nearest linked company in its chain. If one company fits several filers on that day, equal names win, then the tax number, then the longer series of reports.
6. Where nothing fits, the answer is "none found". It is never filled with a guess.

## Marks

1. **Right links.** 60 links drawn at random (seed 20261231; 30 by tax number, 30 by name only) are checked by an agent that did not build them, against the text of an annual report at the SEC: does the
   company say that it owns this bank, or its later or earlier name? At least 57 of 60 must be right, and at least 28 of 30 in each half. "Cannot be told" counts as wrong.
2. **Known cases.** Silicon Valley Bank on 2023-03-01, Washington Mutual on 2008-08-01, IndyMac on 2008-06-01, FirstBank Puerto Rico and JPMorgan Chase today must give the right company. Signature Bank and First Republic
   in April 2023 must give "none found": they had no parent and filed their reports with the FDIC.
3. **One answer.** After rule 5 no bank has two filers on one day.

All three must hold. Otherwise the table is not published.

## Already seen when this was written

The coverage is therefore no mark. With the tax number alone, 477 of 4,190 open banks reach an operating SEC company, 81% of all bank assets. Of the banks that failed from 2007 to 2013 it is 90 of 492. Before 2008 the tax
number is mostly empty, so older cases depend on the name. Of 3,521 open banks with a parent in the FDIC data, 3,515 have the same parent in the relationships file.

## Version 1 missed mark 2 and is not published (2026-12-31)

The first build gave 1,508 links for 1,138 banks. Five of the seven known cases were right, but Washington Mutual and IndyMac had no company. No link had been checked by hand and no sample drawn. The causes:

- **Washington Mutual**: the SEC keeps only the present address. The former parent now sits in Texas under another name, so "the state is the same" ruled it out.
- **IndyMac**: the FFIEC file has no owner for this bank at all.

## Version 2: rules and marks, pushed before it was built

Rules 1 to 6 stay. Rule 3 gets two more ways, both weaker and both named in the table:

- **name, other state**: the cleaned name equals a present or former name of the filer, no filer of that name is in the same state, only one filer in the whole country has that name, and the name holds a word that is
  not a common banking word.
- **bank name**: only for days on which no owner is recorded and nothing else fits. The filer is a bank or bank holding company by its industry code (6021, 6022, 6029, 6035, 6036, 6712), sits in the state of the bank, and its
  present or a former name has exactly the same uncommon words as the name of the bank. Exactly one such filer may have reported during the life of the bank.

Marks:

1. **Right links**, checked as described above on random links (seed 20261231): 30 by tax number, 30 by name, 20 by name in another state, 20 by bank name. Needed: 28 of 30 and 18 of 20. The first two groups must pass, otherwise nothing is
   published. If one of the two new groups misses its mark, that way of linking is taken out again and the table is published without it. If a group has fewer links than its sample, all are checked and 90% must be right.
2. **Known cases.** The seven from above must be right. Washington Mutual and IndyMac prove little now, because the new rules were made with them in view. So nine failed banks that nobody has looked up in the table yet are added, one month before
   they failed: BankUnited (BankUnited Financial), Downey Savings (Downey Financial), Colonial Bank (Colonial BancGroup), Corus Bank (Corus Bankshares), Guaranty Bank in Texas (Guaranty Financial Group), Franklin Bank in Houston
   (Franklin Bank Corp), NetBank (NetBank Inc), Frontier Bank in Washington (Frontier Financial), Integrity Bank in Georgia (Integrity Bancshares). At least 7 of the 9 must give the right company, and none a wrong one.
3. **One answer** per bank and day, as before.

If mark 2 or 3 is missed, or a main group of mark 1, there is no version 3 on these files: the table stays unpublished.

## Result of version 2, 2027-01-01

1,834 links for 1,364 banks and 979 filers. Two agents that had not built the links and were not shown how they were made read the annual reports of 100 random links.

| Mark | Needed | Result | |
| --- | --- | --- | --- |
| 1. By tax number | 28 of 30 | 26 | **fail** |
| 1. By name, same state | 28 of 30 | 26 | **fail** |
| 1. By name, other state | 18 of 20 | 2 | **fail** |
| 1. By bank name | 18 of 20 | 5 | **fail** |
| 2. The seven known cases | 7 | 7 | pass |
| 2. Nine cases nobody had looked up | 7 right, none wrong | 7 right, 2 "none found" | pass |
| 3. One answer per bank and day | no overlap | none | pass |

Without the two weak ways Washington Mutual, IndyMac and NetBank would have no company again.

### What went wrong

- **By tax number and by name.** In 4 of the 8 wrong links the period began after the bank's certificate had ended. The Federal Reserve number lives on after a merger, the FDIC certificate does not, and the rules did not
  cut the link there. In the whole table 72 of these 1,503 links have that fault. Three more are wrong at the day of a merger: the period ends just before or starts on the day the owner changed. One is a different company of the same name.
- **By name, other state, and by bank name.** Bank names repeat. The only filer of a name in the country is usually another bank whose namesake never reported to the SEC. The known cases had hidden this: famous banks have rare names.

The known cases passed and the random sample did not. A check on well-known cases alone would have let this table through.

### Changes made while building

"FSB" and other short forms of legal forms were first treated as names; they were added to the common words after the first build of version 2, when IndyMac was still missing. The nine new cases and the samples were opened after that.

### What happens now

As fixed above, there is no version 3 on these files. The code stays as an experiment with its tests, `scripts/experiments/bank_sec_parents.py`, and nothing in the pipeline uses it. Cutting links at the end of the certificate is the obvious repair.
Whether it would be enough is not known: this sample has been used up, and a new attempt needs a new one, with its own marks.
