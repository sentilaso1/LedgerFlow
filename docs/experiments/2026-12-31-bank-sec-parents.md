# Which SEC company stands behind a bank?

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
