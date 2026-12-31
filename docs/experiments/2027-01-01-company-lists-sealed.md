# Sealed: which annual reports of 2025 and 2026 will show a different profit later?

**Early look, 2026-12-28: behind.** The list of 2025 holds 12 reports whose profit was changed so far; 15.8 were needed to be on course. The final count is due in January 2028.

Date: 2027-01-01. The rules below were pushed before the lists were made, and the fingerprints of the lists before anyone looked at an outcome.

## Why now

The [test on 2016 to 2024](2026-12-30-company-restatements.md) passed its 15% mark by less than one report and asked for a confirmation on reports filed in 2025. Their two years end in December 2027. Waiting until then to make the list would leave room for
doubt about when it was made. So it is made and sealed today.

## Lists

- The same script, figures, settings and seeds as before, nothing changed. For reports filed in 2025 the model learns only from reports whose two years ended before January 1, 2025; for 2026, before January 1, 2026.
- 200 reports for each filing year. 2026 holds the reports the SEC data had on 2026-12-28.
- The files name companies and stay private. Their SHA-256 fingerprints are published here. The lists of the three simple orders (smallest assets, latest filing, earlier changes) are sealed in the same file, because later data could change them.

**Not a perfect forecast.** Part of the two years has already passed, so some outcomes were public when the lists were sealed. Nobody had looked at them, and the model cannot see them: it uses only values public on the filing day. The part after
today is a true forecast.

## Final marks

Scored in January 2028 for 2025 and in January 2029 for 2026, with the definitions of the first test. Confirmed if both hold for the reports filed in 2025:

1. at least 15% of the listings with a known outcome were changed later;
2. at least 25% more changed reports than the best of the three simple orders.

If confirmed, the list can be built as a product. If not, it is closed. The reports of 2026 are scored the same way and reported, whatever they show.

## Early look

After the fingerprints are public, the outcomes up to 2026-12-28 are counted once, for the reports filed in 2025. To know what to expect at this point, the lists of 2016 to 2024 are counted on the same clock: only changes filed by December 28 of the
year after filing.

The forecast is called **on course** if both hold, otherwise **behind**:

- the list of 2025 holds at least 75% of the average number of changed reports that the lists of 2016 to 2024 held at the same point;
- it holds at least 25% more than the best simple order of 2025.

The early look decides nothing. It does not replace the final marks and does not change the lists.

---

# Fingerprints (sealed 2027-01-01, before any outcome was looked at)

| Filing year | Reports to choose from | File, 4 orders of 200 | SHA-256 |
| --- | ---: | --- | --- |
| 2025 | 5,015 | `profit_changes_filed_2025.csv` | `e7e525c63f928c2c49b99750ff942be6c7c1685857a1668158b51b80d0b978b8` |
| 2026, up to 2026-12-28 | 4,966 | `profit_changes_filed_2026.csv` | `8a85865e153c9f779379bd6d8063af50431e7004ca8f02fa19237221832b1715` |

---

# Early look (counted 2027-01-01, after the fingerprints were pushed in commit `0a11083`)

| Lists of 200, changes filed by December 28 of the next year | Model | Best simple order |
| --- | ---: | ---: |
| 2016 to 2024, average per year | 21.1 | |
| 2016 to 2024, lowest and highest year | 11 and 41 | |
| **2025** | **12** | **11** |

| Condition | Needed | Counted | |
| --- | --- | --- | --- |
| 75% of the average of earlier years at this point | 15.8 | 12 | **missed** |
| 25% more than the best simple order (smallest assets, latest filing: 11 each) | 13.75 | 12 | **missed** |

**The forecast is behind.** By the rule above this decides nothing, but nobody should build on this list now.

- It was a quiet year: 2.13% of all 5,015 reports filed in 2025 were changed so far, the lowest share since 2016 (2.13% to 4.20%). That explains a part of the low number, not the missing lead over the simple orders.
- On the list 6.0% were changed so far, 2.8 times the share of all reports. In the first test it was nearly 4 times.
- The data is complete: 10-K filings run to 2026-12-28 with the usual number per month, and 159 of the 200 listed companies have filed again.

## Correction

The text above says that the model "uses only values public on the filing day". That is not true for one of its figures: the **industry** is the one the SEC shows today, as the page of the first test says. An independent agent pointed this out. Without the
industry the model would pick 144 of the same 200 reports for 2025 and hold 13 changed ones instead of 12, so it does not flatter the result. The sealed lists stay as they are.

## Check

The agent recounted all four orders of 2025 with its own queries (12, 11, 11, 4), the share of all reports, and the year 2021 (41), rebuilt both sealed lists without a difference, and confirmed the fingerprints. It found no training outcome from after January 1 of
the filing year.

Rerun: `python scripts/experiments/company_lists.py early --cache FILE`, which needs the private file.
