# User trial: Crypto Market Intraday dashboard

Date: 2027-01-01. Two AI agents played the reader. This is not feedback from real users.

**Role:** BI analyst at a small payment company that sells customers' Bitcoin and Ether on Coinbase every day.
**Question from the boss:** at which kind of time should we sell, how much can we sell in an hour without being a big part of the market, and was last week normal?
**Given:** a picture of the dashboard, nothing else.

## First version: no decision possible

The reader could not name a time and guessed a size of about $0.5 million of Bitcoin from the height of a bar. There was no limit for Ether, because its bars were hidden
on top of those of Bitcoin.

| Problem named | Change |
| --- | --- |
| No view by hour of the day | Two charts, one per coin, with the traded value of a typical hour |
| No size to plan with; bars had to be read by eye | A table with a typical hour, a quiet hour and 5% of a quiet hour |
| The period is not stated, and gaps cannot be seen | The table shows the period, the hours counted and the minutes without a trade |
| Price axes do not start at zero | Said in the introduction |
| Warning sign on the table | The title now says that it holds 50 minutes; Superset shows the sign when a table reaches its limit |

Before that, my own look at the page had found that both coins were drawn in the same colour. Every chart now names its colours.

## Second version, a new reader: a decision with numbers

"Provisionally 13:00 to 16:00 UTC, at most about $336 thousand of Bitcoin and $114 thousand of Ether in an hour. The dashboard cannot say whether last week was normal."

Checked: the table says $336,209 and $113,573, and a separate query in Trino gives the same quiet hours ($6,724,176 and $2,271,458 over 166 hours). The reader gave the size
moderate trust and the time low trust, because each hour of the day rests on about seven days. That is right.

Changed afterwards: "typical" and "quiet" are now defined on the page.

## Not solved

- One holiday week has no other week to compare with. This needs weeks of capture, with the computer running.
- The free trade feed has no spread and no order book, so the dashboard cannot say what price a sale would get.
