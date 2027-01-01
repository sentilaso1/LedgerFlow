"use strict";
// Shares and failures of one county. Kept apart from the page so that tests can run it with Node.
// A county is { banks: [[cert, name], ...], years: { 2026: [[bank, deposits, offices, main office], ...] }, failed: { cert: [day, buyer] } }.
// Rows are sorted by deposits, largest first. Deposits are thousands of dollars.
const CountyMath = (() => {
  const USUAL_PER_OFFICE = 1e6;  // one billion dollars; half of all offices have less than a tenth of that

  function summary(county, year) {
    const rows = county.years[year];
    if (!rows) return null;
    const total = rows.reduce((sum, r) => sum + r[1], 0), share = v => total ? v / total : null;
    return {
      total, banks: rows.length, offices: rows.reduce((sum, r) => sum + r[2], 0),
      largest: share(rows[0][1]), top3: share(rows.slice(0, 3).reduce((sum, r) => sum + r[1], 0)),
      rows: rows.map(([bank, deposits, offices, main]) => ({ cert: county.banks[bank][0], name: county.banks[bank][1], deposits, offices, main: main === 1, share: share(deposits) })),
    };
  }

  /** A bank with a tenth of the county or more, and far more money per office than people nearby bring. */
  const looksBookedFromElsewhere = row => row.share >= 0.1 && row.deposits / row.offices > USUAL_PER_OFFICE;

  /** Year of the last June 30 before a day such as "2023-03-10". */
  const juneBefore = day => +day.slice(0, 4) - (+day.slice(5, 7) < 7 ? 1 : 0);

  /** Banks with an office here on the last June 30 before they failed, largest share first. */
  function failures(county) {
    const found = [];
    for (const [cert, [day, buyer]] of Object.entries(county.failed)) {
      const june = juneBefore(day), row = summary(county, june)?.rows.find(r => r.cert === +cert);
      if (row) found.push({ name: row.name, day, buyer, june, share: row.share, offices: row.offices });
    }
    return found.sort((a, b) => b.share - a.share || (a.day < b.day ? -1 : 1));
  }

  return { summary, failures, juneBefore, looksBookedFromElsewhere };
})();
if (typeof module !== "undefined") module.exports = CountyMath;
