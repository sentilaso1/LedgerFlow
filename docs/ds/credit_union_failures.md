# Datasheet: failed US credit unions with their charter numbers

[`credit_union_failures.csv`](credit_union_failures.csv): one row per federally insured credit union that was liquidated by the NCUA or merged with its money, January 2009 to September 2026. 205 rows.

Source: the NCUA's [list of conservatorships and liquidations](https://ncua.gov/support-services/conservatorships-liquidations) and its
[quarterly call reports](https://ncua.gov/analysis/credit-union-corporate-call-report-data/quarterly-data), read on 2027-01-01. The NCUA did not make or check this file. Its list has no charter number, so the two cannot be joined without this work.

| Column | Meaning |
| --- | --- |
| `charter_number` | The key of the call reports (`CU_NUMBER`). Empty for seven corporate credit unions, which file another report |
| `name`, `city`, `state` | As on the list of failures |
| `name_in_reports` | As in the last call report |
| `failure_date`, `type` | Day and type on the list. Voluntary liquidations and conservatorships are left out |
| `last_report`, `assets_last_report_usd` | Quarter end of the last call report found, and the total assets in it, in dollars |
| `linked_by` | `name and state`: same name and state, and it stopped reporting around that day. `by hand`: spelled differently, chosen by name and place |

Before you use it:

- Some links by hand are a judgement. The weakest are H.A.A. in Houston (the reports say HHA), Olean in Olean (the reports say Olean Tile Employees) and East Central, for which the list gives no place.
- The list starts in 2009. A credit union that failed earlier is not in it, and its absence does not mean that it survived.
- Most credit unions that disappear merge without help. They are not failures and not here.

Used in: [does the way we list banks work for credit unions?](../experiments/2027-01-01-credit-unions.md)
