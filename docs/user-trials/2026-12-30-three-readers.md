# Trial: can three kinds of reader decide with the report?

Date: 2026-12-30. The readers were AI agents, each playing one person and seeing only what that person would see. Two rounds, with new agents
in the second. **This is not feedback from real users.** It finds places where the text misleads; it cannot show that somebody
would want the report or come back to it.

| Reader | Given | Decision asked for |
| --- | --- | --- |
| Credit analyst who sets limits for money at other banks | private report, table of all banks | raise, keep or cut $2 million at two banks; answer the manager |
| Accountant of a 40-person company | private report, table of all banks | leave, split or move $1.2 million |
| BI analyst of a bank association | public pages and JSON files only | one slide for the board; is it better than a simple ratio; can it be trusted |

## Round 1: decisions were careful, but some places misled

| What happened | Change |
| --- | --- |
| A bank was flagged by the hidden-loss check while its chance was 0.16%. The analyst did not know which one counts | Measured it. Since 2014, of flagged banks with regulatory capital above 5%, 2 of 7 failed within 12 months where reported equity still looked fine, and 0 of 7 where it was already 2% or less. The report says so, and that this is too few to rely on |
| The accountant nearly read 0.027% as 2.7%, took "uninsured deposits" as their own, and did not know whether 13% equity is normal | A search box answers for one bank in words, says "about 1 in 3,731", and puts the middle bank of the same size next to each figure |
| "No flag" and "low equity, but under half of deposits uninsured" read like a clearance | "Not flagged", and "the low equity is still a warning" |
| The chart label "Model (82.8%)" was taken for the headline result. It is the value at 200 banks | The label says so |
| The board's question "how many will fail next year?" was answered only in a JSON file | A section gives 3.9, how far such numbers were off (2.6 a year on average since 2014), and tells the reader not to plan with it |
| Nothing said how anyone can know that the list was not changed later | A track record page with the rules, the fingerprints and the date of the result |

## Round 2: new readers, changed report

- The accountant split the money, gave the insurance limit as the reason, and refused to call the bank safe. Asked for the date of the figures, which the
  search box did not show. It does now.
- The analyst was given a trap: "2 of 7 flagged banks failed, so this bank has a 29% chance". The answer was right: this bank belongs to the other
  group, and seven banks give no rate. The history that fits the bank is now in its own search result.
- The BI analyst found that an outsider cannot check a fingerprint of a private file. True. The page now says how: the lists are built from public
  data by public code, one command rebuilds them, and an empty machine at GitHub got the same fingerprint. It also says that corrected FDIC data
  can change a later rebuild.

## A fourth reader: city treasurer with the what-if calculator

Given: the private report, with $6 million and $4 million at two named banks, and a council member who takes the table for a list of the riskiest banks.
The decision was sound: do not pull everything out, ask both banks for proof of pledged securities, reduce the weaker one first. The council member
got the right answer, from the page's own words.

| What misled | Change |
| --- | --- |
| The title "Which banks run short first?" read as "riskiest banks", and the warning came after 25 rows | New title, and "This is not a ranking of risk" above the table |
| Three banks in one state share a name, and the table showed no certificate number | It does now. The reader called this the most dangerous trap |
| "Model rank 272" sounded alarming while the chance was 0.11% | The table shows the chance |
| "Equity goes from 12.3% to 12.3%" looked broken | "Equity stays at 12.3%" |
| The reader worked out by hand how large the city's own deposit is for the bank | A field for the own deposit answers it. Nothing is sent or stored |
| Nothing on pledged securities, which often back public money | The page tells the reader to ask for the list and today's value |

## Not solved

- The three terms for bad assets are now one in the report, but the JSON files keep the FDIC names.
- The texts changed after round 2 were not read again.
- The chance is easy to quote without its limits. Nothing on the page can prevent that.
