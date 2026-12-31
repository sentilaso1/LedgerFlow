# Sealed: which annual reports of 2025 and 2026 will show a different profit later?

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
