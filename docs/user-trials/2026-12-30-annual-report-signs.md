# Trial: can an analyst choose what to read with `annual_report_signs`?

Date: 2026-12-30. The reader was an AI agent playing an analyst at a small credit fund, with the datasheet and read-only SQL on the one table.
**This is not feedback from a real user.**

Task: 30 new annual reports, time to read 5 closely. Choose them, answer a colleague who says "both signs, so 15% chance the accounts are fake", and tell the
boss what share of the 2025 reports were withdrawn.

The choice was sensible (the two reports with a sign, then three by large losses and past lateness), and the other 25 were not called clean. The colleague got the right answer:
a withdrawal is not fraud, and 14.9% is the rate of a group. The 2025 share was given as 2.4% so far, a floor because no two-year window is over.

| What misled, or was missing | Change |
| --- | --- |
| The `analyst` role was refused on `ds.annual_report_signs` | Access works as designed through `published.`; the datasheet now says so and its queries use it |
| The table stops at 200 days after the year end, and the datasheet did not say so. The latest filers are the ones to worry about | Stated first among the limits, with their number |
| The example query showed only reports with both signs and hid a company with repeated withdrawals | It shows every report with a sign, sorted |
| "Divide by all reports" gives a floor, and dividing by known outcomes for an open year gives 100% | Floor, ceiling and the trap are explained |
| 14.9% stood without counts or spread | 89 of 597, and 5.7% to 25.9% by year |
| Two columns were not described | Added |
| No way to open the notice, so no way to see which figures are bad | Links to the report, the latest notice before it and the withdrawal |

Not solved: no filter for funds, and the period a notice concerns is only in its text. The datasheet was not read again after these changes.
