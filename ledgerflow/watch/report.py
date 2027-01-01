"""Self-contained HTML report renderer (inline CSS + inline SVG, no external requests, no JS)."""

from __future__ import annotations

import html
import json
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

from ledgerflow.watch.backtest import WELL_CAPITALIZED_PCT, BacktestResult, EraTopNRow

FLAGGED_BY_TEXT = {
    "model": "model",
    "run_risk": "hidden-loss check",
    "both": "model and hidden-loss check",
}
REPORTING_LAG_DAYS = 90
CAPITAL_FLOOR_PCT = 2.0
PUBLIC_SITE = "https://sentilaso1.github.io/LedgerFlow/bank-watch/"

# Privacy rule: when `public` is True, no operating bank's name or FDIC cert may appear anywhere
# in the rendered HTML (nor in `backtest.json`); only failed banks may be named.


@dataclass(frozen=True)
class WatchResult:
    """Combined walk-forward backtest and latest-quarter watchlist payload for report rendering."""

    as_of_date: date
    scored_rows: int
    scored_quarters: int
    features_snapshot_id: int
    solvency_snapshot_id: int
    failures_snapshot_id: int
    scored_at: datetime
    backtest: BacktestResult
    watchlist: Any = ()
    banks_scored: int | None = None
    regulatory_capital: Mapping[int, float] | None = None  # leverage ratio by FDIC certificate
    expected_failures: float | None = None  # sum of the latest quarter's chances
    lookup: Mapping[str, Any] | None = None  # every scored bank, for the private one-bank search

    def to_public_dict(self) -> dict[str, Any]:
        """Public JSON-serializable dictionary containing zero operating-bank identifiers."""
        return {
            "as_of_date": self.as_of_date.isoformat(),
            "scored_rows": self.scored_rows,
            "scored_quarters": self.scored_quarters,
            "features_snapshot_id": self.features_snapshot_id,
            "solvency_snapshot_id": self.solvency_snapshot_id,
            "failures_snapshot_id": self.failures_snapshot_id,
            "scored_at": self.scored_at.isoformat(),
            "backtest": self.backtest.to_dict(),
        }


def _esc(value: Any) -> str:
    """HTML-escape any dynamic text value."""
    return html.escape("" if value is None else str(value), quote=True)


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    return str(type(value).__name__) == "NAType"


def _fmt_pct(value: float | None, decimals: int = 1) -> str:
    if _is_missing(value):
        return "—"
    return f"{float(value):.{decimals}f}%"


def _fmt_rate_pct(value: float | None, decimals: int = 3) -> str:
    if _is_missing(value):
        return "—"
    return f"{100.0 * float(value):.{decimals}f}%"


def _fmt_num(value: float | None, decimals: int = 1) -> str:
    if _is_missing(value):
        return "—"
    return f"{float(value):,.{decimals}f}"


def _fmt_assets_thousands(asset_thousands: Any) -> str:
    """Format total assets (given in USD thousands) into compact human-readable USD."""
    if _is_missing(asset_thousands):
        return "—"
    val = float(asset_thousands)
    if val >= 1_000_000.0:
        return f"${val / 1_000_000.0:,.2f}B"
    if val >= 1_000.0:
        return f"${val / 1_000.0:,.1f}M"
    return f"${val:,.0f}K"


def _fmt_rank_change(change: Any, new_on_list: Any) -> str:
    is_new = False if _is_missing(new_on_list) else bool(new_on_list)
    if _is_missing(change):
        return "new on list" if is_new else "—"
    delta = int(change)
    if delta == 0:
        text = "same"
    else:
        text = f"{abs(delta):,} place{'' if abs(delta) == 1 else 's'} {'riskier' if delta > 0 else 'safer'}"
    return f"{text}, was not on this list" if is_new else text


def _hidden_loss_text(row: Mapping[str, Any]) -> str:
    """Outcome of the hidden-loss check for one bank, including why it could not be flagged."""
    adjusted, uninsured = row.get("adjusted_equity_to_assets_pct"), row.get("uninsured_deposits_pct")
    if not _is_missing(row.get("run_risk_flag")) and bool(row.get("run_risk_flag")):
        return "flagged"
    if _is_missing(adjusted) or _is_missing(uninsured):
        return "not checked: figures not reported"
    if float(adjusted) <= CAPITAL_FLOOR_PCT:
        return "not flagged: under half of deposits uninsured. The low equity is still a warning"
    return "not flagged"


def _past_rate(score: float, bt: BacktestResult) -> float | None:
    """How often banks with a score in the same band failed within 12 months in the backtest."""
    for band in bt.score_bands:
        if band.low <= score < band.high or (band.include_high and score == band.high):
            return band.observed_rate
    return None


def _chance_html(row: Mapping[str, Any], bt: BacktestResult) -> str:
    score = row.get("score")
    if _is_missing(score):
        return "—"
    decimals = 1 if float(score) >= 0.01 else 2
    return (
        f"{_esc(_fmt_rate_pct(score, decimals))}"
        f'<br><span class="muted">similar: {_esc(_fmt_rate_pct(_past_rate(float(score), bt), decimals))}</span>'
    )


def _thin_equity_text(bt: BacktestResult) -> str:
    """What happened to banks with almost no reported equity, in one or two sentences."""
    strong, weak = bt.thin_equity_since_2014[:2] if len(bt.thin_equity_since_2014) >= 2 else (None, None)
    lead = (
        "Reported equity drops when bond prices fall; regulatory capital usually leaves those price moves out."
    )
    if strong is None or weak is None:
        return lead
    return (
        f"{lead} Since 2014, of {strong.banks:,} banks with equity of 2% or less and regulatory capital above 5%, "
        f"{strong.failed} failed within 12 months. With regulatory capital of 5% or less, {weak.failed} of "
        f"{weak.banks:,} did. Price losses still matter if a bank has to sell its bonds, as in a deposit run."
    )


def _hidden_loss_outcome_text(bt: BacktestResult) -> str:
    """What the flag has meant so far, and what to do when it disagrees with the model's chance."""
    if len(bt.hidden_loss_since_2014) < 3:
        return ""
    hidden, visible, _ = bt.hidden_loss_since_2014
    return (
        f"A flag means little equity after bond losses and many uninsured deposits, whether or not reported equity shows it. Since 2014, "
        f"among flagged banks with regulatory capital above 5%, {hidden.failed} of {hidden.banks} failed within 12 months where "
        f"reported equity still looked fine (above 2%), and {visible.failed} of {visible.banks} where it was already 2% or less. That is "
        f"too few to rely on, in either direction. The chance does not see this risk at all, so a low chance does not cancel a flag. Ask the bank where it would get cash if "
        f"depositors left."
    )


def _next_year_text(result: WatchResult) -> str:
    """This quarter's expected number of failures with how far such numbers were off."""
    recent = [y for y in result.backtest.yearly_expected_actual if y.year >= 2014]
    if result.expected_failures is None or not recent:
        return ""
    miss = sum(abs(y.expected_failures - y.actual_failures) for y in recent) / len(recent)
    return (
        f"The estimates for the {result.banks_scored or 0:,} banks add up to {result.expected_failures:.1f} failures from "
        f"{(result.as_of_date + timedelta(days=1)).isoformat()} to {(result.as_of_date + timedelta(days=365)).isoformat()}. Do not plan with this number: for {recent[0].year} to "
        f"{recent[-1].year} the estimates made at each year end were off by {miss:.1f} on average (together {sum(y.expected_failures for y in recent):.0f} "
        f"expected, {sum(y.actual_failures for y in recent)} happened), and they were far too low when the 2008 crisis started."
    )


def _listed_text(bt: BacktestResult) -> str:
    """The other side of the headline: how many of the listed banks failed."""
    row = next((r for r in reversed(bt.era_top_n) if r.n == 25), None)
    if row is None:
        return ""
    return (
        f"Being listed does not mean a bank is likely to fail. In {row.era} the top 25 held "
        f"{row.distinct_banks_flagged:,} different banks, and {row.caught} of them failed within a year of being "
        f"listed. {row.failed_banks - row.caught} other banks failed without being in the top 25."
    )


def _iter_watchlist_rows(watchlist: Any) -> list[Mapping[str, Any]]:
    if watchlist is None:
        return []
    if hasattr(watchlist, "to_dict"):
        return list(watchlist.to_dict(orient="records"))
    if isinstance(watchlist, Sequence):
        return list(watchlist)
    return []


def _nudge_label_ys(ys: list[float], min_gap: float, lo: float, hi: float) -> list[float]:
    """Separate direct SVG line-end label Y coordinates so labels do not overlap."""
    indexed = sorted(enumerate(ys), key=lambda pair: pair[1])
    adjusted = [y for _, y in indexed]
    for i in range(1, len(adjusted)):
        if adjusted[i] - adjusted[i - 1] < min_gap:
            adjusted[i] = adjusted[i - 1] + min_gap
    if adjusted and adjusted[-1] > hi:
        shift = adjusted[-1] - hi
        adjusted = [max(lo, y - shift) for y in adjusted]
        for i in range(len(adjusted) - 2, -1, -1):
            if adjusted[i + 1] - adjusted[i] < min_gap:
                adjusted[i] = max(lo, adjusted[i + 1] - min_gap)
    out = [0.0] * len(ys)
    for (orig_idx, _), y_val in zip(indexed, adjusted, strict=True):
        out[orig_idx] = y_val
    return out


def _render_last_era_svg(era_rows: Sequence[EraTopNRow]) -> str:
    """Render an inline SVG line chart of caught % by N for the latest era with direct labels."""
    if not era_rows:
        return '<p class="muted">No completed label quarters available for chart.</p>'

    last_era = era_rows[-1].era
    rows = [r for r in era_rows if r.era == last_era]
    if not rows:
        return '<p class="muted">No completed label quarters available for chart.</p>'

    width, height = 680.0, 300.0
    left, right, top, bottom = 52.0, 480.0, 24.0, 256.0
    plot_w = right - left
    plot_h = bottom - top

    ns = [r.n for r in rows]
    n_min, n_max = min(ns), max(ns)

    def x_pos(n_val: int) -> float:
        if n_max == n_min:
            return left + plot_w / 2.0
        return left + (float(n_val - n_min) / float(n_max - n_min)) * plot_w

    def y_pos(pct: float | None) -> float:
        clamped = 0.0 if pct is None else max(0.0, min(100.0, float(pct)))
        return bottom - (clamped / 100.0) * plot_h

    series_defs = [
        ("Model", "var(--c-model)", "", [r.caught_pct for r in rows]),
        ("Lowest equity/assets", "var(--c-eq)", "6,4", [r.low_equity_caught_pct for r in rows]),
        (
            "Most bad assets/equity",
            "var(--c-nca)",
            "2,4",
            [r.high_noncurrent_to_equity_caught_pct for r in rows],
        ),
    ]

    parts: list[str] = [
        f'<svg class="chart" viewBox="0 0 {int(width)} {int(height)}" role="img" '
        f'aria-label="Caught percentage by review budget N in era {_esc(last_era)}">',
        f"<title>Caught percentage by N ({_esc(last_era)})</title>",
    ]

    for tick in (0, 25, 50, 75, 100):
        y = y_pos(float(tick))
        parts.append(
            f'<line x1="{left:.1f}" y1="{y:.1f}" x2="{right:.1f}" y2="{y:.1f}" '
            'stroke="var(--border)" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{left - 8:.1f}" y="{y + 4:.1f}" text-anchor="end" '
            f'fill="var(--muted)" font-size="12">{tick}%</text>'
        )

    for n_val in ns:
        x = x_pos(n_val)
        parts.append(
            f'<line x1="{x:.1f}" y1="{bottom:.1f}" x2="{x:.1f}" y2="{bottom + 5:.1f}" '
            'stroke="var(--muted)" stroke-width="1" />'
        )
        parts.append(
            f'<text x="{x:.1f}" y="{bottom + 20:.1f}" text-anchor="middle" '
            f'fill="var(--muted)" font-size="12">{int(n_val)}</text>'
        )

    parts.append(
        f'<text x="{(left + right) / 2.0:.1f}" y="{height - 4:.1f}" text-anchor="middle" '
        'fill="var(--muted)" font-size="12">Banks reviewed per quarter (N)</text>'
    )

    end_ys = [y_pos(vals[-1]) for _, _, _, vals in series_defs]
    label_ys = _nudge_label_ys(end_ys, min_gap=16.0, lo=top + 4.0, hi=bottom - 2.0)

    for (label, color, dash, vals), label_y in zip(series_defs, label_ys, strict=True):
        pts = [(x_pos(n_val), y_pos(v)) for n_val, v in zip(ns, vals, strict=True)]
        pts_attr = " ".join(f"{px:.1f},{py:.1f}" for px, py in pts)
        dash_attr = f' stroke-dasharray="{dash}"' if dash else ""
        parts.append(
            f'<polyline fill="none" stroke="{color}" stroke-width="2.4"{dash_attr} points="{pts_attr}" />'
        )
        for px, py in pts:
            parts.append(f'<circle cx="{px:.1f}" cy="{py:.1f}" r="3.4" fill="{color}" />')
        last_pct = _fmt_pct(vals[-1], 1)
        parts.append(
            f'<text x="{right + 10:.1f}" y="{label_y + 4:.1f}" fill="{color}" '
            f'font-size="12" font-weight="600">{_esc(label)}: {_esc(last_pct)} at {n_max}</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


def _lookup_html(result: WatchResult) -> str:
    """Search box that answers for one bank in words. Private report only: it holds every operating bank."""
    if not result.lookup:
        return ""
    bands = [[100 * b.low, 100 * b.high, None if b.observed_rate is None else 100 * b.observed_rate]
             for b in result.backtest.score_bands]
    extra = {
        "bands": bands,
        "report_date": (result.as_of_date - timedelta(days=REPORTING_LAG_DAYS)).isoformat(),
        "flag_history": [[r.label, r.banks, r.failed] for r in result.backtest.hidden_loss_since_2014],
    }
    data = json.dumps({**result.lookup, **extra}, separators=(",", ":")).replace("<", "\\u003c")
    return (
        '<section class="card" id="find-a-bank">'
        "<h2>Find one bank</h2>"
        '<p><label for="bank-query">Name or FDIC certificate number</label><br>'
        '<input id="bank-query" type="search" autocomplete="off" placeholder="for example 11519"></p>'
        '<div id="bank-answer" aria-live="polite"></div>'
        '<div id="who-first"></div>'
        "<noscript><p>The search needs JavaScript. The file all_banks has the same banks.</p></noscript>"
        f'<script type="application/json" id="bank-data">{data}</script>'
        f"<script>{_LOOKUP_JS}</script>"
        "</section>"
    )


_LOOKUP_JS = r"""
(function () {
  var data = JSON.parse(document.getElementById('bank-data').textContent);
  var box = document.getElementById('bank-query'), out = document.getElementById('bank-answer');
  var total = data.banks.length;
  var labels = ['Equity / assets', 'The same after bond losses that equity leaves out', 'Regulatory capital / assets',
                'Bad assets (seriously late, not earning interest, or repossessed) / assets',
                'Uninsured share of all deposits at the bank (not yours)'];
  var notes = ['higher is safer', 'higher is safer', 'higher is safer; above 5% counts as well capitalized', 'lower is safer',
               'lower is safer in a deposit run'];
  function el(tag, text, cls) {
    var n = document.createElement(tag); if (text !== undefined) n.textContent = text; if (cls) n.className = cls; return n;
  }
  function pct(v, d) { return v === null ? 'not reported' : v.toFixed(d === undefined ? 2 : d) + '%'; }
  function money(k) {
    return k === null ? 'size not reported' : k >= 1e6 ? '$' + (k / 1e6).toFixed(1) + 'B in assets' : '$' + (k / 1e3).toFixed(0) + 'M in assets';
  }
  function small(v) { return v >= 1 ? v.toFixed(1) : v >= 0.1 ? v.toFixed(2) : v.toFixed(3); }
  function flagCase(b) {
    var h = data.flag_history, strong = b[10] !== null && b[10] > 5, visible = b[8] !== null && b[8] <= 2;
    if (h.length < 3) return '';
    var row = h[strong ? (visible ? 1 : 0) : 2];
    return 'Banks like this one since 2014 (flagged, ' + row[0] + '): ' + row[2] + ' of ' + row[1] +
      ' failed within 12 months. That is too few to rely on, in either direction. Ask the bank where it would get cash if depositors left.';
  }
  function dollars(k) {
    return k >= 1e6 ? '$' + (k / 1e6).toFixed(1) + 'B' : k >= 1e3 ? '$' + (k / 1e3).toFixed(1) + 'M' : '$' + Math.round(k) + 'K';
  }
  // Same rules as ledgerflow/watch/scenario.py
  function scenario(f, points, sharePct) {
    var drop = Math.min(1, Math.max(0, points * data.scenario.duration / 100));
    var cash = f[0], afs = f[1] * (1 - drop), htm = f[2] * (1 - drop), hidden = f[3] + f[2] * drop, equity = f[4] - f[1] * drop;
    var assets = f[5], unins = f[6], out = unins * sharePct / 100, free = cash + afs;
    var trapped = 100 * (equity - hidden) / assets <= data.scenario.equity_line;
    return {
      out: out, cash: cash, afs: afs, htm: htm, hidden: hidden, trapped: trapped,
      before: 100 * f[4] / assets, equity: 100 * equity / assets, after: 100 * (equity - hidden) / assets,
      sellsKept: out > free && htm > 0, borrow: Math.max(0, out - free - htm),
      usable: trapped ? free : free + htm, breaking: Math.min(1, Math.max(0, (trapped ? free : free + htm) / unins)), byEquity: trapped && htm > 0
    };
  }
  window.ledgerflowScenario = scenario;
  function slider(box, id, text, max, step, value) {
    var p = el('p'), label = el('label'), shown = el('strong'), input = el('input');
    label.htmlFor = id; label.appendChild(document.createTextNode(text + ' ')); label.appendChild(shown);
    input.type = 'range'; input.id = id; input.min = 0; input.max = max; input.step = step; input.value = value;
    p.appendChild(label); p.appendChild(el('br')); p.appendChild(input); box.appendChild(p);
    return { input: input, shown: shown };
  }
  function whoFirst(box) {
    if (!data.scenario) return;
    box.appendChild(el('h3', 'If uninsured depositors leave, where do cash and bonds run out first?'));
    box.appendChild(el('p', 'This is not a ranking of risk. Since 2014, where 40% or less of the uninsured deposits had to leave for this, about 1 in 860 bank reports was followed by a failure within a year, against 1 in 1,450 for the rest. ' +
      'It shows whom to ask about credit lines, because how much each bank could borrow is not public.'));
    var rate = slider(box, 'all-rate-rise', 'Interest rates rise by', 4, 0.5, 0);
    var share = slider(box, 'all-deposits-leave', 'Uninsured deposits that leave:', 100, 5, data.scenario.outflow);
    var out = el('div'), byCert = {}; out.id = 'who-first-result'; box.appendChild(out);
    data.banks.forEach(function (b) { byCert[b[0]] = b; });
    function update() {
      var pts = Number(rate.input.value), pc = Number(share.input.value), rows = [], total = 0;
      rate.shown.textContent = pts + (pts === 1 ? ' point' : ' points'); share.shown.textContent = pc + '%'; out.textContent = '';
      Object.keys(data.scenario.banks).forEach(function (c) {
        if (!byCert[c]) return;
        var s = scenario(data.scenario.banks[c], pts, pc); total += 1;
        if (s.breaking < pc / 100) rows.push([byCert[c], s]);
      });
      rows.sort(function (x, y) { return x[1].breaking - y[1].breaking || x[0][0] - y[0][0]; });
      out.appendChild(el('p', rows.length.toLocaleString('en-US') + ' of ' + total.toLocaleString('en-US') + ' banks that report every figure this needs would have to borrow or run short of equity. Banks borrow all the time; the question is whether they could borrow enough in time. ' +
        (rows.length ? 'Below are the ' + Math.min(25, rows.length) + ' that get there with the fewest withdrawals.' : '')));
      if (!rows.length) return;
      var wrap = el('div', undefined, 'table-wrap'), table = el('table'), head = el('tr');
      ['Bank (FDIC certificate)', 'Uninsured deposits that must leave', 'Before this happens', 'Must borrow in this case', 'Uninsured share of deposits', 'Chance of failing in 12 months'].forEach(function (h) { head.appendChild(el('th', h)); });
      table.appendChild(head);
      rows.slice(0, 25).forEach(function (r) {
        var b = r[0], s = r[1], tr = el('tr');
        [b[1] + ', ' + b[2] + ' (' + b[0] + ')', Math.round(100 * s.breaking) + '%', s.byEquity ? 'bond losses take its equity' : 'cash and bonds are used up',
          s.borrow > 0 ? dollars(s.borrow) : 'nothing', pct(b[12], 0), small(b[6]) + '%'].forEach(function (v) { tr.appendChild(el('td', v)); });
        table.appendChild(tr);
      });
      wrap.appendChild(table); out.appendChild(wrap);
    }
    rate.input.addEventListener('input', update); share.input.addEventListener('input', update); update();
  }
  function calculator(b) {
    var f = data.scenario && data.scenario.banks[String(b[0])], box = el('div');
    box.appendChild(el('h3', 'What if rates rise or depositors leave?'));
    if (!f) { box.appendChild(el('p', 'Not possible: the bank does not report every figure this needs.')); return box; }
    var rate = slider(box, 'rate-rise', 'Interest rates rise by', 4, 0.5, 0);
    var share = slider(box, 'deposits-leave', 'Uninsured deposits that leave:', 100, 5, data.scenario.outflow);
    var own = el('p'), ownLabel = el('label', 'Your own deposit there, in dollars (optional, stays on this page): '), mine = el('input');
    ownLabel.htmlFor = 'own-deposit'; mine.type = 'number'; mine.id = 'own-deposit'; mine.min = 0; mine.step = 'any';
    own.appendChild(ownLabel); own.appendChild(mine); box.appendChild(own);
    var result = el('div'); result.id = 'scenario-result'; result.setAttribute('aria-live', 'polite'); box.appendChild(result);
    function update() {
      var pts = Number(rate.input.value), pc = Number(share.input.value), s = scenario(f, pts, pc), text;
      rate.shown.textContent = pts + (pts === 1 ? ' point' : ' points'); share.shown.textContent = pc + '%';
      result.textContent = '';
      if (s.out <= 0) text = 'No uninsured deposits leave, so there is nothing to pay out.';
      else if (s.out <= s.cash) text = 'The bank can pay ' + dollars(s.out) + ' from its cash of ' + dollars(s.cash) + '.';
      else if (!s.sellsKept && s.borrow === 0) text = 'The bank pays out ' + dollars(s.out) + ': all its cash, and ' + dollars(s.out - s.cash) +
        ' from selling bonds it holds for sale.';
      else text = 'If ' + pc + '% leave, the bank must pay out ' + dollars(s.out) + '. Cash and bonds held for sale give ' + dollars(s.cash + s.afs) + '.' +
        (s.sellsKept ? ' It has to sell bonds it meant to keep, which puts ' + (s.hidden > 0 ? 'losses of ' + dollars(s.hidden) + ' into its books.' : 'no loss into its books.') : '') +
        (s.borrow > 0 ? ' That would not be enough: it would have to borrow ' + dollars(s.borrow) + ' or sell loans.' : '');
      result.appendChild(el('p', text));
      var eq = s.sellsKept ? s.after : s.equity;
      result.appendChild(el('p', (s.before.toFixed(1) === eq.toFixed(1) ? 'Equity stays at ' + eq.toFixed(1) + '% of assets.' + (!s.sellsKept && s.hidden > 0 ? ' Losses of ' + dollars(s.hidden) + ' on bonds it keeps are not in this figure.' : '') :
        'Equity goes from ' + s.before.toFixed(1) + '% to ' + eq.toFixed(1) + '% of assets.') +
        (eq <= data.scenario.equity_line ? ' That is ' + data.scenario.equity_line + '% or less: very little is left.' : '')));
      if (s.equity <= data.scenario.equity_line) {
        result.appendChild(el('p', 'Equity is already ' + data.scenario.equity_line + '% or less before anyone leaves, so equity is the first question here. ' +
          (s.breaking >= 1 ? 'Cash and bonds held for sale would cover all uninsured deposits.' :
            'Cash and bonds held for sale cover ' + Math.round(100 * s.breaking) + '% of uninsured deposits.')));
      } else result.appendChild(el('p', s.breaking >= 1 ? 'With this rise in rates, all uninsured deposits could leave before the bank must borrow or runs short of equity.' :
        'Breaking point with this rise in rates: when ' + Math.round(100 * s.breaking) + '% of uninsured deposits leave, ' +
        (s.byEquity ? 'it has to sell bonds at a loss that takes equity to ' + data.scenario.equity_line + '% or less.' : 'its cash and bonds are used up.')));
      var deposit = Number(mine.value) / 1000;
      if (deposit > 0) result.appendChild(el('p', s.usable <= 0 ? 'The bank has no cash or bonds it could use to pay your deposit.' : deposit > s.usable ?
        'Your deposit of ' + dollars(deposit) + ' is more than the ' + dollars(s.usable) + ' the bank can raise from cash and all bonds it could sell. Ask how fast it could pay you, and with what.' :
        'Your deposit of ' + dollars(deposit) + ' alone is ' + (100 * deposit / s.usable < 1 ? 'less than 1' : Math.round(100 * deposit / s.usable)) + '% of the ' + dollars(s.usable) +
        ' the bank can raise from cash and all bonds it could sell.'));
      if (deposit > 250) result.appendChild(el('p', 'Insurance covers $250,000 per depositor and ownership category, so usually about ' + dollars(deposit - 250) + ' of it is not insured.'));
    }
    rate.input.addEventListener('input', update); share.input.addEventListener('input', update); mine.addEventListener('input', update); update();
    box.appendChild(el('p', 'This is arithmetic, not a forecast. It leaves out credit lines, bonds already pledged and new deposits, which are not public. ' +
      'The start value of 40% is the share that the international bank rules (Basel) assume leaves within 30 days for uninsured company deposits; Silicon Valley Bank lost about a quarter of all its deposits in one day. ' +
      'Bond losses from a rise in rates can be about a third larger than shown. If your deposit is backed by pledged securities, as is common for public money, ' +
      'ask for the list and today\u2019s value. Since 2014, 11 of 9,443 bank reports with a breaking point below 40% were followed by a failure within a year (0.12%), ' +
      'against 167 of 242,915 others (0.07%). Nearly all of the 11 belong to spring 2023. So use this for a question to the bank, not as a warning.', 'muted'));
    box.appendChild(el('h4', 'What to ask the bank'));
    var ask = el('ul');
    ['How much can you borrow today, from whom, and how much of that is unused?', 'Which bonds are already pledged, and what is left?',
     'How much of your deposits comes from your ten largest customers?', 'How have deposits changed since ' + data.report_date + '?',
     'Can you spread our money over insured accounts at other banks, or pledge securities for it?'].forEach(function (q) { ask.appendChild(el('li', q)); });
    box.appendChild(ask);
    return box;
  }
  function show(b) {
    var card = el('div'), rank = b[5], chance = b[6], flag = b[7], band = null;
    data.bands.forEach(function (x) { if (chance >= x[0] && (chance < x[1] || x[1] === 100)) band = x; });
    var where = rank <= 25 || flag ? 'On the list of banks to review first' : rank <= 100 ? 'On the list of banks to watch' :
      'Not on the list of banks to review or watch';
    card.appendChild(el('h3', b[1] + ', ' + b[2] + ' (certificate ' + b[0] + ', ' + money(b[3]) + ')'));
    card.appendChild(el('p', 'Figures from the bank\u2019s report for ' + data.report_date + '.', 'muted'));
    card.appendChild(el('p', where + '. Rank ' + rank.toLocaleString('en-US') + ' of ' + total.toLocaleString('en-US') +
      ', where 1 is the riskiest. The chance says more than the rank. Estimated chance of failing within 12 months: ' + small(chance) + '%, about 1 in ' +
      Math.max(1, Math.round(100 / Math.max(chance, 0.0001))).toLocaleString('en-US') + '.' +
      (band && band[2] !== null ? ' How such estimates turned out: of past bank reports with an estimate between ' + band[0] + '% and ' + band[1] + '%, ' +
        small(band[2]) + '% were followed by a failure within 12 months. If the two numbers differ, plan with the higher one.' : '') +
      (b[13] === null || b[13] === undefined ? '' : ' A quarter ago the estimate was ' + small(b[13]) + '%. Sudden moves at a low level have not meant more failures.')));
    var after = b[9], unins = b[12];
    card.appendChild(el('p', flag ? 'Hidden-loss check: flagged. Little equity is left after bond losses and at least half of the deposits ' +
      'are uninsured. The chance above does not include this. ' + flagCase(b) :
      after === null || unins === null ? 'Hidden-loss check: not possible, the bank does not report the figures.' :
      after <= 2 ? 'Hidden-loss check: not flagged, because under half of the deposits are uninsured. The low equity is still a warning.' :
      'Hidden-loss check (bond losses that equity leaves out): not flagged.'));
    var wrap = el('div', undefined, 'table-wrap'), table = el('table'), head = el('tr'), med = data.medians[b[4]];
    ['Figure', 'This bank', 'Middle bank of its size group', 'How to read it'].forEach(function (h) { head.appendChild(el('th', h)); });
    table.appendChild(head);
    labels.forEach(function (label, i) {
      var tr = el('tr'); tr.appendChild(el('td', label)); tr.appendChild(el('td', pct(b[8 + i])));
      tr.appendChild(el('td', med ? pct(med[i]) : '-')); tr.appendChild(el('td', notes[i])); table.appendChild(tr);
    });
    wrap.appendChild(table); card.appendChild(wrap);
    card.appendChild(calculator(b));
    card.appendChild(el('p', 'A low chance does not protect a deposit. FDIC insurance covers up to $250,000 per depositor, per bank, ' +
      'per ownership category; accounts of one company usually count together. If a bank fails, insured money is usually back within days. For the rest ' +
      'the depositor gets a claim that is paid as the bank\u2019s assets are sold, which can take years and may not cover everything.'));
    return card;
  }
  whoFirst(document.getElementById('who-first'));
  box.addEventListener('input', function () {
    var q = box.value.trim().toUpperCase(); out.textContent = '';
    if (q.length < 2) return;
    var hits = /^\d+$/.test(q) ? data.banks.filter(function (b) { return String(b[0]) === q; }) : [];
    if (!hits.length) hits = data.banks.filter(function (b) { return b[1].toUpperCase().indexOf(q) >= 0; });
    if (!hits.length) {
      out.appendChild(el('p', 'No scored bank matches. That says nothing about its safety. Check the legal name, or ask the bank for its ' +
        'FDIC certificate number. Credit unions are not FDIC banks and are never in this list.'));
    } else if (hits.length === 1) { out.appendChild(show(hits[0])); }
    else {
      out.appendChild(el('p', hits.length + ' banks match. Choose one' + (hits.length > 40 ? ' or type more of the name' : '') + '. Banks can share a name, so compare the FDIC certificate number with your bank:'));
      var ul = el('ul');
      hits.slice(0, 40).forEach(function (b) {
        var li = el('li'), btn = el('button', b[1] + ', ' + b[2] + ' (certificate ' + b[0] + ', ' + money(b[3]) + ')'); btn.type = 'button';
        btn.addEventListener('click', function () { out.textContent = ''; out.appendChild(show(b)); });
        li.appendChild(btn); ul.appendChild(li);
      });
      out.appendChild(ul);
    }
  });
})();
"""


def _tbody(rows: list[str], columns: int, empty: str) -> str:
    """Table body, or one spanning cell when there is nothing to show."""
    return f"<tbody>{''.join(rows) or f'<tr><td colspan={columns}>{_esc(empty)}</td></tr>'}</tbody>"


def _budget_text(bt: Any) -> str:
    """The decision in words: what the next step up in review budget buys in the latest era."""
    if not bt.era_top_n:
        return ""
    era = bt.era_top_n[-1].era
    by_n = {r.n: r for r in bt.era_top_n if r.era == era}
    small, large = by_n.get(25), by_n.get(100)
    if small is None or large is None:
        return ""
    gain = large.caught - small.caught
    best_rule = max(small.low_equity_caught, small.high_noncurrent_to_equity_caught)
    return (
        f"In {era}, 25 banks per quarter catch {small.caught} of {small.failed_banks} failures; the better "
        f"single-ratio screen catches {best_rule}. Going from 25 to 100 banks costs "
        f"{large.reviews - small.reviews:,} more reviews and catches {gain} more."
    )


def _range_text(bt: Any) -> str:
    """How much the headline moves with the random training sample."""
    span = bt.headline_member_range
    if span is None:
        return ""
    return (
        f"The score is the average of five models, each trained on a different random sample of healthy banks. "
        f"Taken one at a time they catch between {span[0]} and {span[1]} at 25 banks per quarter, so a "
        f"difference of a few banks is noise."
    )


def _crisis_text(bt: Any) -> str:
    """The worst underestimate of a year's failures: the ranking holds in a crisis, the count does not."""
    if not bt.yearly_expected_actual:
        return ""
    worst = max(bt.yearly_expected_actual, key=lambda y: y.actual_failures - y.expected_failures)
    return (
        f"The expected number of failures lags when a crisis starts: at the end of {worst.year} the scores "
        f"added up to {worst.expected_failures:.0f}, and {worst.actual_failures} banks failed in the next "
        f"12 months. Use the ranking, not the count, when conditions change."
    )


def _simple_rule_text(bt: Any) -> str:
    """Eras in which a single ratio did about as well as the model at 25 banks."""
    parts = [
        f"{r.era}: {r.caught} against {max(r.low_equity_caught, r.high_noncurrent_to_equity_caught)}"
        for r in bt.era_top_n
        if r.n == 25
    ]
    return f"Model against the better single ratio at 25 banks, by period: {'; '.join(parts)}." if parts else ""


def _lens_text(bt: Any) -> str:
    """One sentence per case that the model ranked as safe and the hidden-loss check flagged."""
    parts = []
    for cs in bt.case_studies:
        if cs.run_risk_flag and cs.score_rank > 100:
            parts.append(
                f"{cs.name} was ranked {cs.score_rank:,} of {cs.banks_scored:,} by the model "
                f"{cs.lead_days} days before it failed. Its reported equity left out losses on its bonds. With those "
                f"losses taken out, equity was {_fmt_pct(cs.adjusted_equity_to_assets_pct, 2)} of assets, and the "
                f"hidden-loss check flagged it."
            )
    missed = [cs.name for cs in bt.case_studies if not cs.run_risk_flag and cs.score_rank > 100]
    if missed:
        parts.append(f"Neither check flagged {' or '.join(missed)}.")
    return " ".join(parts)


_CSS = """
:root {
  color-scheme: light dark;
  --bg: #f8fafc;
  --surface: #ffffff;
  --fg: #0f172a;
  --muted: #475569;
  --border: #cbd5e1;
  --accent-bg: #eff6ff;
  --c-model: #1d4ed8;
  --c-eq: #b45309;
  --c-nca: #0f766e;
  --badge-review-bg: #fee2e2;
  --badge-review-fg: #991b1b;
  --badge-monitor-bg: #fef3c7;
  --badge-monitor-fg: #92400e;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0b1120;
    --surface: #111827;
    --fg: #e2e8f0;
    --muted: #94a3b8;
    --border: #334155;
    --accent-bg: #1e293b;
    --c-model: #60a5fa;
    --c-eq: #fbbf24;
    --c-nca: #2dd4bf;
    --badge-review-bg: #450a0a;
    --badge-review-fg: #fecaca;
    --badge-monitor-bg: #451a03;
    --badge-monitor-fg: #fde68a;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0;
  background: var(--bg);
  color: var(--fg);
  font: 15px/1.55 system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
}
main { max-width: 1080px; margin: 0 auto; padding: 1.5rem 1rem 3rem; }
header.hero {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 1.25rem 1.5rem;
  margin-bottom: 1.5rem;
}
h1 { font-size: 1.45rem; line-height: 1.3; margin: 0 0 0.5rem; }
h2 { font-size: 1.15rem; margin: 0 0 0.75rem; }
h3 { font-size: 0.98rem; margin: 1.1rem 0 0.5rem; }
section.card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 1.25rem 1.5rem;
  margin-bottom: 1.25rem;
}
p { margin: 0 0 0.75rem; }
.meta, .muted { color: var(--muted); font-size: 0.9rem; }
.table-wrap { width: 100%; overflow-x: auto; -webkit-overflow-scrolling: touch; margin: 0.5rem 0 1rem; }
table { width: 100%; border-collapse: collapse; font-size: 0.88rem; font-variant-numeric: tabular-nums; }
th, td {
  padding: 0.45rem 0.6rem;
  border-bottom: 1px solid var(--border);
  text-align: left;
  vertical-align: top;
}
th { font-weight: 600; background: var(--accent-bg); vertical-align: bottom; }
td.era { white-space: nowrap; }
td.num, th.num { text-align: right; }
td.num { white-space: nowrap; }
td.low { color: var(--badge-review-fg); font-weight: 600; }
svg.chart { width: 100%; max-width: 680px; height: auto; display: block; margin: 0.75rem 0; }
ul.limits { margin: 0.5rem 0 0; padding-left: 1.25rem; }
ul.limits li { margin-bottom: 0.35rem; }
input[type="range"] { width: min(100%, 28rem); }
input[type="number"] { font: inherit; padding: 0.4rem; width: min(100%, 12rem); }
input[type="search"] {
  width: min(100%, 28rem);
  font: inherit;
  padding: 0.5rem 0.6rem;
  border: 1px solid var(--muted);
  border-radius: 6px;
  background: var(--bg);
  color: var(--fg);
}
#bank-answer button { font: inherit; background: none; border: 0; padding: 0.2rem 0; color: var(--c-model); text-align: left; cursor: pointer; }
.badge {
  display: inline-block;
  padding: 0.1rem 0.45rem;
  border-radius: 4px;
  font-size: 0.78rem;
  font-weight: 600;
}
.badge-review { background: var(--badge-review-bg); color: var(--badge-review-fg); }
.badge-monitor { background: var(--badge-monitor-bg); color: var(--badge-monitor-fg); }
""".strip()


def render(result: WatchResult, public: bool = True) -> str:
    """Render the bank watchlist backtest (and private watchlist when `public` is False) as HTML."""
    # Privacy invariant: when public is True, no operating bank's name or FDIC cert may appear
    # anywhere in the output; only failed banks (case studies and missed failures) may be named.
    bt = result.backtest
    caught_25 = bt.headline_caught_since_2014
    failed_25 = bt.headline_failed_since_2014
    headline = (
        f"Reviewing 25 banks each quarter would have caught {caught_25} of {failed_25} failures since 2014"
    )
    cutoff_txt = bt.label_cutoff_date.isoformat() if bt.label_cutoff_date is not None else "n/a"
    quarter_end = (result.as_of_date - timedelta(days=REPORTING_LAG_DAYS)).isoformat()
    edition = "Public backtest summary" if public else "Internal quarterly watchlist and backtest"

    era_rows_html: list[str] = []
    for er in bt.era_top_n:
        era_rows_html.append(
            "<tr>"
            f'<td class="era">{_esc(er.era)}</td>'
            f'<td class="num">{er.n}</td>'
            f'<td class="num">{er.quarters}</td>'
            f'<td class="num">{er.failed_banks}</td>'
            f'<td class="num">{er.caught}</td>'
            f'<td class="num">{_esc(_fmt_pct(er.caught_pct))}</td>'
            f'<td class="num">{er.low_equity_caught} ({_esc(_fmt_pct(er.low_equity_caught_pct))})</td>'
            f'<td class="num">{er.high_noncurrent_to_equity_caught} '
            f"({_esc(_fmt_pct(er.high_noncurrent_to_equity_caught_pct))})</td>"
            f'<td class="num">{er.distinct_banks_flagged:,}</td>'
            f'<td class="num">{er.reviews:,}</td>'
            f'<td class="num">{_esc(_fmt_num(er.extra_reviews_per_extra_bank, 1))}</td>'
            f'<td class="num">{_esc(_fmt_num(er.median_lead_days, 0))}</td>'
            "</tr>"
        )

    case_rows_html: list[str] = []
    for cs in bt.case_studies:
        first_rr = cs.first_run_risk_date.isoformat() if cs.first_run_risk_date is not None else "never"
        rr_txt = "flagged" if cs.run_risk_flag else "not flagged"
        case_rows_html.append(
            "<tr>"
            f"<td>{_esc(cs.name)}</td>"
            f'<td class="num">{cs.cert}</td>'
            f"<td>{_esc(cs.as_of_date.isoformat())}</td>"
            f"<td>{_esc(cs.label_faildate.isoformat())}</td>"
            f'<td class="num">{cs.lead_days}</td>'
            f'<td class="num">{cs.score_rank:,} / {cs.banks_scored:,}</td>'
            f'<td class="num">{_esc(_fmt_pct(cs.equity_to_assets_pct, 2))}</td>'
            f'<td class="num">{_esc(_fmt_pct(cs.adjusted_equity_to_assets_pct, 2))}</td>'
            f'<td class="num">{_esc(_fmt_pct(cs.uninsured_deposits_pct, 1))}</td>'
            f"<td>{_esc(rr_txt)}</td>"
            f"<td>{_esc(first_rr)}</td>"
            "</tr>"
        )

    rr_rows_html: list[str] = []
    for rr in bt.run_risk_by_year:
        f24_txt = f"{rr.failed_within_24m:,}" if rr.failed_within_24m is not None else "—"
        rr_rows_html.append(
            "<tr>"
            f"<td>{rr.year}</td>"
            f'<td class="num">{rr.assessable:,}</td>'
            f'<td class="num">{rr.flagged:,}</td>'
            f'<td class="num">{rr.failed_within_12m:,}</td>'
            f'<td class="num">{_esc(f24_txt)}</td>'
            "</tr>"
        )

    band_rows_html: list[str] = []
    for sb in bt.score_bands:
        label = f"{100 * sb.low:g}% to {100 * sb.high:g}%"
        band_rows_html.append(
            "<tr>"
            f"<td>{_esc(label)}</td>"
            f'<td class="num">{sb.n:,}</td>'
            f'<td class="num">{sb.failures:,}</td>'
            f'<td class="num">{_esc(_fmt_rate_pct(sb.mean_score, 3))}</td>'
            f'<td class="num">{_esc(_fmt_rate_pct(sb.observed_rate, 3))}</td>'
            "</tr>"
        )

    yearly_rows_html: list[str] = []
    for yr in bt.yearly_expected_actual:
        yearly_rows_html.append(
            "<tr>"
            f"<td>{yr.year}</td>"
            f"<td>{_esc(yr.as_of_date.isoformat())}</td>"
            f'<td class="num">{yr.banks:,}</td>'
            f'<td class="num">{_esc(_fmt_num(yr.expected_failures, 2))}</td>'
            f'<td class="num">{yr.actual_failures:,}</td>'
            "</tr>"
        )

    thin_rows_html = [
        f'<tr><td>{_esc(t.label)}</td><td class="num">{t.banks:,}</td><td class="num">{t.failed:,}</td></tr>'
        for t in bt.thin_equity_since_2014
    ]

    missed_rows_html: list[str] = []
    for mb in bt.missed_since_2014:
        missed_rows_html.append(
            "<tr>"
            f"<td>{_esc(mb.name)}</td>"
            f'<td class="num">{mb.cert}</td>'
            f"<td>{_esc(mb.stalp)}</td>"
            f"<td>{_esc(mb.as_of_date.isoformat())}</td>"
            f"<td>{_esc(mb.label_faildate.isoformat())}</td>"
            f'<td class="num">{mb.score_rank:,} (best in its last 12 months {mb.best_score_rank:,})</td>'
            f'<td class="num">{_esc(_fmt_pct(mb.equity_to_assets_pct, 2))}</td>'
            f'<td class="num">{_esc(_fmt_pct(mb.noncurrent_assets_to_assets_pct, 2))}</td>'
            f'<td class="num">{_esc(_fmt_pct(mb.roa, 2))}</td>'
            "</tr>"
        )

    sections: list[str] = [
        # (1) Headline
        '<header class="hero">'
        f"<h1>{_esc(headline)}</h1>"
        f"<p>{_esc(_listed_text(bt))}</p>"
        f'<p class="meta">{_esc(edition)}. Bank figures are from the reports for {_esc(quarter_end)}. The list '
        f"is about failures after {_esc(result.as_of_date.isoformat())}. Past failures counted up to {_esc(cutoff_txt)}. Tested on "
        f"{bt.complete_quarters:,} quarters ({bt.complete_rows:,} bank reports).</p>"
        "</header>",
        # (2) How many banks to review
        '<section class="card" id="review-budget">'
        "<h2>How many banks to review</h2>"
        f"<p><strong>{_esc(_budget_text(bt))}</strong></p>"
        "<p>Each January the model is trained again, only on outcomes already known by then, and scores the "
        "banks of that year. The two single-ratio screens get the same number of reviews. A failure counts "
        "as caught when the bank was on the list in at least one quarter of its last 12 months.</p>"
        f"<p>{_esc(_range_text(bt))}</p>"
        f"{_render_last_era_svg(bt.era_top_n)}"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Period</th><th class=\"num\">Banks reviewed per quarter</th><th class=\"num\">Quarters</th>"
        "<th class=\"num\">Failed</th><th class=\"num\">Caught</th><th class=\"num\">Caught %</th>"
        "<th class=\"num\">Caught by lowest equity</th><th class=\"num\">Caught by most bad assets to equity</th>"
        "<th class=\"num\">Different banks listed</th><th class=\"num\">Reviews</th>"
        "<th class=\"num\">Added reviews per added catch, against the row above</th><th class=\"num\">Days from first listing to failure, median</th>"
        "</tr></thead>"
        f"{_tbody(era_rows_html, 12, 'No data')}"
        "</table></div>"
        "</section>",
        '<section class="card" id="next-12-months">'
        "<h2>The next 12 months</h2>"
        f"<p>{_esc(_next_year_text(result))}</p>"
        "<p>This quarter's list names banks that are still open, so it stays private. A fingerprint of the file (SHA-256, a number that "
        "changes when any character changes) was "
        f'<a href="{PUBLIC_SITE}forecasts.json">published</a> before the outcomes are known, and the public '
        '<a href="https://github.com/sentilaso1/LedgerFlow/commits/main/docs/watch/forecasts.json">history of that file</a> shows '
        "when. A year later the list is scored against the failures: "
        f'<a href="{PUBLIC_SITE}track-record.html">track record</a>. This proves that the list did not change. It does not prove that the '
        "method was chosen without knowing past failures.</p>"
        "</section>",
        # (3) What the model cannot see
        '<section class="card" id="hidden-loss-check">'
        "<h2>What the model cannot see</h2>"
        f"<p><strong>{_esc(_lens_text(bt))}</strong></p>"
        "<p>The model learned from failures caused by bad loans. A deposit run is different: a bank can report "
        "good loans and profits while its bonds are worth less than its books say. Losses on bonds held to "
        "maturity are disclosed but not taken out of equity. The hidden-loss check takes them out. It flags a bank "
        "when what is left is 2% of assets or less and at least half of its deposits are uninsured. Small "
        "banks that do not report uninsured deposits cannot be checked.</p>"
        "<p><strong>What if depositors had simply left?</strong> In a replay where 40% of uninsured deposits leave, the last public "
        "reports of Silicon Valley Bank, Signature and First Republic all show a bank that must borrow or sell bonds at a loss it cannot "
        "take. But in every quarter of 2022 to 2024 between 152 and 294 other banks looked the same, and nearly all of them were "
        "fine: since 2014, 0.12% of such reports were followed by a failure within a year, against 0.07% of the others. So this is a calculator in the private report, not a warning "
        '(<a href="https://github.com/sentilaso1/LedgerFlow/blob/main/docs/experiments/2026-12-30-rate-and-run-scenarios.md">method and '
        "result</a>).</p>"
        "<h3>Failed bank case studies (last report before failure)</h3>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Bank</th><th class=\"num\">Cert</th><th>Report public by</th><th>Failure date</th>"
        "<th class=\"num\">Days before failure</th><th class=\"num\">Model rank</th>"
        "<th class=\"num\">Equity / assets</th><th class=\"num\">Equity after bond losses</th>"
        "<th class=\"num\">Uninsured deposits</th><th>Hidden-loss check</th><th>First flagged</th>"
        "</tr></thead>"
        f"{_tbody(case_rows_html, 11, 'No matching case studies')}"
        "</table></div>"
        "<h3>Banks flagged by the hidden-loss check, and what happened</h3>"
        f"<p>{_esc(_hidden_loss_outcome_text(bt))}</p>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Listed in any quarter of</th><th class=\"num\">Banks that report the figures</th><th class=\"num\">Flagged banks</th>"
        "<th class=\"num\">Failed within 12m</th><th class=\"num\">Failed within 24m</th>"
        "</tr></thead>"
        f"{_tbody(rr_rows_html, 5, 'No data')}"
        "</table></div>"
        "</section>",
        # (4) How far to trust it
        '<section class="card" id="trust-and-limits">'
        "<h2>How far to trust it</h2>"
        "<h3>Estimated chance against what happened</h3>"
        "<p>Banks are grouped by their estimated chance of failing within 12 months. The last column is the share "
        "that did fail.</p>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Estimated chance</th><th class=\"num\">Bank reports</th><th class=\"num\">Followed by failure</th>"
        "<th class=\"num\">Average estimate</th><th class=\"num\">Actually failed</th>"
        "</tr></thead>"
        f"<tbody>{''.join(band_rows_html)}</tbody>"
        "</table></div>"
        "<h3>Banks with reported equity of 2% of assets or less, since 2014</h3>"
        '<div class="table-wrap"><table>'
        "<thead><tr><th>Regulatory capital (leverage ratio)</th><th class=\"num\">Banks</th>"
        "<th class=\"num\">Failed within 12 months</th></tr></thead>"
        f"{_tbody(thin_rows_html, 3, 'No data')}"
        "</table></div>"
        "<h3>Expected versus actual failures (last quarter of each year)</h3>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Year</th><th>As-of date</th><th class=\"num\">Banks</th>"
        "<th class=\"num\">Expected failures</th><th class=\"num\">Actual failures, next 12 months</th>"
        "</tr></thead>"
        f"{_tbody(yearly_rows_html, 5, 'No data')}"
        "</table></div>"
        "<h3>Failures missed since 2014 (neither top 25 nor hidden-loss check)</h3>"
        f"<p>With both checks together, {failed_25 - len(bt.missed_since_2014)} of {failed_25} were caught. Only "
        "reports at least 12 months old are tested, so a bank that failed recently is shown with an older report.</p>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Bank</th><th class=\"num\">Cert</th><th>State</th><th>Report public by</th>"
        "<th>Failure date</th><th class=\"num\">Model rank</th>"
        "<th class=\"num\">Equity / assets</th><th class=\"num\">Bad assets / assets</th>"
        "<th class=\"num\">ROA</th>"
        "</tr></thead>"
        f"{_tbody(missed_rows_html, 9, 'None')}"
        "</table></div>"
        "<h3>Limits</h3>"
        '<ul class="limits">'
        f"<li>{_esc(_crisis_text(bt))}</li>"
        f"<li>{_esc(_simple_rule_text(bt))}</li>"
        "<li>Bank figures include corrections made after the scoring day. Weak banks correct more often, mostly downwards, so real "
        "results can be worse. Tested in January 2027: when the last report before each failure is ignored, 34 of 58 "
        "failures since 2014 are still caught. In seven quarters of 2003 to 2006 with early copies, 22 of the top 25 "
        "stayed the same on average.</li>"
        "<li>The hidden-loss check was designed after the 2023 regional bank failures and rests on few "
        "historical failures.</li>"
        "<li>Public quarterly ratios do not see unbooked fair-value losses on loan portfolios or "
        "deposit concentration by industry, venture client base, or depositor relationship.</li>"
        "<li>Failures caused by internal fraud or falsified statements are not visible in reported "
        "accounting ratios prior to discovery.</li>"
        "<li>Made by the LedgerFlow project from public FDIC data. Nobody independent has validated the model.</li>"
        "<li>This report is an analytical screening backtest; it is not a supervisory rating and "
        "not investment advice.</li>"
        "</ul>"
        "</section>",
    ]

    # (5) Private watchlist section: strictly omitted when `public` is True.
    if not public:
        watch_rows_html: list[str] = []
        of_banks = f" of the {result.banks_scored:,} banks scored this quarter" if result.banks_scored else ""
        for row in _iter_watchlist_rows(result.watchlist):
            tier = str(row.get("tier", "monitor"))
            flagged_by = str(row.get("flagged_by", ""))
            flagged_txt = FLAGGED_BY_TEXT.get(flagged_by, flagged_by)
            low = [
                " low" if not _is_missing(row.get(c)) and float(row[c]) <= CAPITAL_FLOOR_PCT else ""
                for c in ("equity_to_assets_pct", "adjusted_equity_to_assets_pct")
            ]
            badge_cls = "badge-review" if tier == "review" else "badge-monitor"
            change_txt = _fmt_rank_change(row.get("rank_change"), row.get("new_on_list"))
            standout = row.get("standout")
            standout_txt = "none" if _is_missing(standout) or not standout else str(standout)
            standout_txt = standout_txt.replace("Adjusted equity/assets", "Equity after bond losses").replace("Noncurrent assets", "Bad assets")
            capital = (result.regulatory_capital or {}).get(int(row["cert"]))
            capital_low = " low" if not _is_missing(capital) and capital <= WELL_CAPITALIZED_PCT else ""
            watch_rows_html.append(
                "<tr>"
                f"<td>{_esc(row.get('name', ''))}<br><span class=\"muted\">{_esc(row.get('stalp', ''))}, "
                f"{_esc(_fmt_assets_thousands(row.get('asset')))}</span></td>"
                f'<td><span class="badge {badge_cls}">{_esc(tier)}</span> '
                f"{_esc(flagged_txt)}</td>"
                f'<td class="num">{int(row["score_rank"]):,}</td>'
                f"<td>{_esc(change_txt)}</td>"
                f'<td class="num">{_chance_html(row, bt)}</td>'
                f'<td class="num{low[0]}">{_esc(_fmt_pct(row.get("equity_to_assets_pct"), 2))}</td>'
                f'<td class="num{low[1]}">{_esc(_fmt_pct(row.get("adjusted_equity_to_assets_pct"), 2))}</td>'
                f'<td class="num{capital_low}">{_esc(_fmt_pct(capital, 2))}</td>'
                f'<td class="num">{_esc(_fmt_pct(row.get("uninsured_deposits_pct"), 0))}</td>'
                f"<td>{_esc(_hidden_loss_text(row))}</td>"
                f"<td>{_esc(standout_txt)}</td>"
                "</tr>"
            )
        sections.insert(
            1,
            '<section class="card" id="current-watchlist">'
            f"<h2>This quarter's watchlist (reports for {_esc(quarter_end)})</h2>"
            '<ul class="limits">'
            "<li><strong>Review</strong> means look at this bank first: model rank 1 to 25, or flagged by the "
            f"hidden-loss check. <strong>Monitor</strong> means rank 26 to 100: look again next quarter. Rank 1 is the "
            f"riskiest{_esc(of_banks)}. Neither word is a rating.</li>"
            "<li><strong>Chance</strong> is the model's estimate that the bank fails within 12 months of "
            f"{_esc(result.as_of_date.isoformat())}. <strong>Similar</strong> is the share of banks with an estimate in "
            "the same range that did fail within 12 months in the past. Both come from the model only, which learned "
            "mostly from bad-loan failures. They do not include the hidden-loss check.</li>"
            f"<li><strong>Compare very low or negative equity with regulatory capital.</strong> {_esc(_thin_equity_text(bt))}</li>"
            "<li><strong>Equity after bond losses</strong> takes out losses on bonds that reported equity leaves out. If those "
            "bonds are worth more than the books say, the figure is higher than reported equity. The <strong>hidden-loss "
            "check</strong> flags a bank when equity after bond losses is 2% of assets or less and at least half of its deposits are "
            "uninsured. No flag is not a clean bill of health: the check looks at nothing else.</li>"
            f"<li id=\"flagged-banks\"><strong>When a bank is flagged but its chance is low.</strong> {_esc(_hidden_loss_outcome_text(bt))}</li>"
            "<li><strong>Regulatory capital</strong> is the leverage ratio supervisors use; 5% is the US line for a well "
            "capitalized bank. Each red figure stands on its own: equity of 2% or less, or regulatory capital of 5% or less.</li>"
            "<li><strong>Stands out</strong> lists figures among the worst 5% of banks of similar size. It does not explain the rank. "
            "ROA is for the year to date, at a yearly rate. Negative equity is what the bank itself reported.</li>"
            f"<li><strong>A bank that is not here is not cleared.</strong> Look it up in all_banks_{_esc(result.as_of_date.isoformat())}.csv, "
            "which comes with this page and has the rank, chance and main figures of every bank scored, or use the search above. If it is not there either, it has no "
            "usable FDIC report under that name: ask the bank for its FDIC certificate number.</li>"
            "</ul>"
            '<div class="table-wrap"><table>'
            "<thead><tr>"
            "<th>Bank</th><th>Listed by</th><th class=\"num\">Rank</th><th>Since last quarter</th>"
            "<th class=\"num\">Chance</th><th class=\"num\">Equity / assets</th>"
            "<th class=\"num\">After bond losses</th><th class=\"num\">Regulatory capital</th><th class=\"num\">Uninsured deposits</th>"
            "<th>Hidden-loss check</th><th>Stands out</th>"
            "</tr></thead>"
            f"{_tbody(watch_rows_html, 11, 'No flagged banks')}"
            "</table></div>"
            "</section>"
        )
        sections.insert(1, _lookup_html(result))

    return (
        "<!DOCTYPE html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n'
        f"<title>LedgerFlow Bank Watchlist &mdash; {_esc(result.as_of_date.isoformat())}</title>\n"
        f"<style>{_CSS}</style>\n"
        "</head>\n"
        "<body>\n"
        f"<main>\n{''.join(sections)}\n</main>\n"
        "</body>\n"
        "</html>\n"
    )
