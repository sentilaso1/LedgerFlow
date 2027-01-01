"use strict";
// What was known on a day. Kept apart from the page so that tests can run it with Node.
// A filing counts from the day after it was filed. A figure is
// [metric, year end, order of its tag, year start, doubtful scale, [[value, filing], ...]], oldest version first.
const AsKnown = (() => {
  const METRIC = 0, END = 1, ORDER = 2, START = 3, DOUBTFUL = 4, CHAIN = 5;

  /** Index of the version that was public on `day`, or -1. */
  function versionOn(company, figure, day) {
    let found = -1;
    figure[CHAIN].forEach(([, filing], i) => { if (company.filings[filing][0] < day) found = i; });
    return found;
  }

  const length = figure => Math.abs((Date.parse(figure[END]) - Date.parse(figure[START])) / 864e5 + 1 - 365);

  const LAST = "9999-12-31";

  /** The value for a metric and year on `day`: best tag first, then the latest filing, then the length closest to a year. */
  function best(company, metric, end, day) {
    let top = null;
    for (const figure of company.figures) {
      if (figure[METRIC] !== metric || figure[END] !== end) continue;
      const at = versionOn(company, figure, day);
      if (at < 0) continue;
      const filed = company.filings[figure[CHAIN][at][1]][0];
      const key = [-figure[ORDER], filed, -length(figure)];
      if (!top || compare(key, top.key) > 0) top = { figure, at, key };
    }
    return top;
  }

  /** What was known on `day`, and what the same search finds today, also when the company has changed its tag since. */
  function pick(company, metric, end, day) {
    const then = best(company, metric, end, day);
    if (!then) return null;
    const now = best(company, metric, end, LAST);
    const [value, filing] = then.figure[CHAIN][then.at], [today] = now.figure[CHAIN][now.at];
    return { figure: then.figure, at: then.at, value, filing: company.filings[filing], today, changed: today !== value,
             otherTag: today !== value && now.figure[ORDER] !== then.figure[ORDER],
             doubtful: then.figure[DOUBTFUL] === 1 || now.figure[DOUBTFUL] === 1 };
  }

  /** Every value ever filed for a metric and year, under any tag, oldest first. */
  function values(company, metric, end) {
    const rows = [];
    for (const figure of company.figures) {
      if (figure[METRIC] !== metric || figure[END] !== end) continue;
      figure[CHAIN].forEach(([value, filing], i) => rows.push({ value, filing: company.filings[filing], order: figure[ORDER], figure, i }));
    }
    return rows.sort((a, b) => compare([a.filing[0], -a.order], [b.filing[0], -b.order]));
  }

  function compare(a, b) {
    for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] > b[i] ? 1 : -1;
    return 0;
  }

  /** Year ends with at least one figure public on `day`, newest first. */
  function years(company, day) {
    const ends = new Set();
    for (const figure of company.figures) if (versionOn(company, figure, day) >= 0) ends.add(figure[END]);
    return [...ends].sort().reverse();
  }

  /** Days on which a filing brought a new figure or a changed one: where a reader may want to stop. */
  function stops(company) {
    return [...new Set(company.filings.map(f => f[0]))].sort();
  }

  const SIMPLE = [1.5, 2, 3, 4, 5, 6, 7, 8, 10, 12, 15, 20, 25, 30, 40, 50, 100];
  function simpleFactor(a, b) {
    if (!a || !b || a === b || a > 0 !== b > 0) return null;
    const ratio = Math.max(a / b, b / a);
    return SIMPLE.find(k => Math.abs(ratio / k - 1) < 0.03) || null;
  }

  /**
   * Likely share splits: filing days on which earnings per share of two or more years moved by the same simple factor
   * while net income stayed. One year alone proves little: $0.01 that becomes $0.02 is also a factor of two.
   * Returns [{ day, ends }], oldest first.
   */
  function splits(company, eps, income) {
    const moves = new Map();
    for (const figure of company.figures) {
      if (figure[METRIC] !== eps) continue;
      const chain = figure[CHAIN], end = figure[END];
      for (let i = 1; i < chain.length; i++) {
        const factor = simpleFactor(chain[i - 1][0], chain[i][0]);
        if (!factor) continue;
        const day = company.filings[chain[i][1]][0], after = new Date(Date.parse(day) + 864e5).toISOString().slice(0, 10);
        const a = best(company, income, end, day), b = best(company, income, end, after);
        if (a && b && a.figure[CHAIN][a.at][0] !== b.figure[CHAIN][b.at][0]) continue;
        const key = `${day}|${factor}`;
        moves.set(key, (moves.get(key) || new Set()).add(end));
      }
    }
    return [...moves].filter(([, ends]) => ends.size > 1).map(([key, ends]) => ({ day: key.split("|")[0], ends: [...ends] }))
      .sort((a, b) => a.day < b.day ? -1 : 1);
  }

  return { versionOn, pick, values, years, stops, splits, METRIC, END, ORDER, START, DOUBTFUL, CHAIN };
})();
if (typeof module !== "undefined") module.exports = AsKnown;
