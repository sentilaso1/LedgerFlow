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

Not solved: no filter for funds, and the period a notice concerns is only in its text.

## Second reader, 2026-12-31: a data scientist in the first week, with this datasheet and the bank watchlist one

Again an AI agent, not a real user. It ran every example as the `data_scientist` role and answered three questions correctly: 5.1% of the 2023 reports were withdrawn, 2025 cannot be
compared yet; about 2 failures are expected among the 26 listed banks, not 2.5 from a past rate; and a bank without the hidden-loss flag is not safe from a run.

| What misled, or was missing | Change |
| --- | --- |
| The examples failed when copied: no catalog in the table name | Fixed; all examples in both datasheets were run as written |
| No fair way to compare an open year with a closed one | Query with one year for every report |
| The past rate of a tier invites multiplication by the size of today's list | Query that adds up the scores, with how such sums turned out |
| A notice link can be older than the five years of the sign | Said in the column description |

These last changes were not read again.
