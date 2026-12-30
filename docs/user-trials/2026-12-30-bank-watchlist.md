# User trial: private bank watchlist, quarter of 2026-09-30

**These users were AI agents playing a role. This is not feedback from real people.** Each agent got the page (text and pictures)
and a task, no code and no explanation. Names of operating banks are left out here.

| Role | Task |
| --- | --- |
| Company treasurer, no statistics | Decide about uninsured cash at three banks: A (model rank 18), B (rank 56), C (not on the page) |
| Credit analyst | Pick five banks to investigate; decide whether to stop business with D and E, both with negative equity |

## Round 1: what the page made them believe

| Reader's conclusion | Check against the data | Cause |
| --- | --- | --- |
| A fails within a year with a chance of "1 in 7" | The model says 2.7%; banks with similar scores failed 4.0% of the time | The page showed ranks but no chance |
| D and E go to the top of the list; stop new business | Since 2014, 104 banks had equity of 2% or less and a leverage ratio above 5%; none failed within 12 months. D and E are both above 5% | Regulatory capital was not on the page |
| "44 of 58" first read as "listed banks usually fail" | 297 different banks were in the top 25; 44 failed | The other side of the number was missing |
| Year-end figures one day before year end look wrong | Figures are for 30 September; 29 December is when they count as public | Only the second date was shown |
| The hidden-loss check may or may not have run for a bank | It ran, or lacked data | The result was not shown |

The negative equity itself is correct: it matches the FDIC source.

## What changed

- Each bank now shows its chance of failing, how often similar scores failed, reported equity, equity after bond losses, regulatory
  capital, uninsured deposits and the result of the hidden-loss check.
- The top of the page says how many listed banks did not fail and which quarter the figures are from.
- A file with every scored bank comes with the page, so a bank that is not listed can be looked up.
- One name for each thing; "+4" became "4 places riskier".
- The model, the ranks and the sealed list did not change (same SHA-256).

My first rewrite warned readers not to trust a low chance when equity is near zero. Measuring it showed the opposite, so the
warning was replaced by the measured numbers.

## Round 2: new agents, same tasks

| Role | Decision | Correct use of the page |
| --- | --- | --- |
| Treasurer | Move most cash out of A; leave B and review next quarter; ask C for its FDIC certificate number | Quoted 2.7% and 4.0% correctly, looked C up in the file, named the misses |
| Credit analyst | Picked the five highest ranks; D: no new uninsured deposits until checked; E: check capital first, do not stop | Quoted 0 of 104 and 24 of 51, and the weak spots (runs, fraud) |

Round 2 still found unclear words: "passed" read as all clear, two names for equity after bond losses, a rounded 0.2% next to 0.1%, and
a figure that rose after "losses". These were fixed afterwards and **not tested again**.

## Still missing for a real decision

Both roles asked for things this data does not hold: their own exposure, ratings, enforcement actions, news since the quarter end, and an
independent check of the model.
