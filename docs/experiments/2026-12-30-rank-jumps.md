# Experiment: is a sudden jump in rank worth an alert?

Method and marks below were written and pushed before any result was computed. Results are added underneath.

A treasurer who holds money at a few banks does not read a list every quarter. They want to be told when something changes. The plan asks for
an alert when a bank's rank moves strongly. Before building it: does a jump say more than the rank itself?

## Definitions, fixed in advance

- **Jump:** the bank's estimated chance of failing is at least 5 times that of the previous quarter, its rank is now in the riskiest 10% of banks
  (it was not in the riskiest 10% a quarter ago), and it is not on the review list (rank 1 to 25 or hidden-loss flag). A bank on the review
  list is already named, so an alert would add nothing.
- **Comparison group:** banks in the same quarter that are in the riskiest 10%, are not on the review list, and did not jump. If a jump says
  nothing beyond the rank, both groups fail equally often. Because ranks inside the 10% can differ, each jump is compared with the five banks of the
  comparison group closest in rank.
- **Outcome:** failure within 12 months of the date the report is public, for quarters whose 12 months are over. Every January the
  model is retrained, so scores of the first quarter of a year come from another model than those of the quarter before. This is what a
  user would get, so these quarters stay in, and are also shown separately.
- Periods: 2001 to 2006, 2007 to 2013, 2014 to 2025.

## Marks

An alert is added only if all hold.

1. In 2007 to 2013 and in 2014 to 2025, banks that jumped failed at least twice as often as their five neighbours in rank.
2. In 2014 to 2025 at least 3 of the banks that failed had a jump in the last 12 months and were never on the review list in those 12 months.
3. In 2014 to 2025 at most 25 alerts per quarter on average.

If mark 1 or 2 fails, the rank itself already says what there is to say, and the "since last quarter" column stays as information without an alert.
