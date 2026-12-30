"""Self-contained HTML report renderer (inline CSS + inline SVG, no external requests, no JS)."""

from __future__ import annotations

import html
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from ledgerflow.watch.backtest import BacktestResult, EraTopNRow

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
        return "new" if is_new else "—"
    delta = int(change)
    sign = f"+{delta}" if delta > 0 else str(delta)
    return f"{sign} (new)" if is_new else sign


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
            "Highest noncurrent/equity",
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
            f'font-size="12" font-weight="600">{_esc(label)} ({_esc(last_pct)})</text>'
        )

    parts.append("</svg>")
    return "\n".join(parts)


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
                f"{cs.lead_days} days before it failed. After its bond losses that capital did not show, equity was "
                f"{_fmt_pct(cs.adjusted_equity_to_assets_pct, 2)} of assets, and the second check flagged it."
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
th { font-weight: 600; background: var(--accent-bg); white-space: nowrap; }
td.era { white-space: nowrap; }
td.num, th.num { text-align: right; white-space: nowrap; }
svg.chart { width: 100%; max-width: 680px; height: auto; display: block; margin: 0.75rem 0; }
ul.limits { margin: 0.5rem 0 0; padding-left: 1.25rem; }
ul.limits li { margin-bottom: 0.35rem; }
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
        rr_txt = "yes" if cs.run_risk_flag else "no"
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
        bracket = "]" if sb.include_high else ")"
        label = f"[{sb.low:g}, {sb.high:g}{bracket}"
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

    missed_rows_html: list[str] = []
    for mb in bt.missed_since_2014:
        missed_rows_html.append(
            "<tr>"
            f"<td>{_esc(mb.name)}</td>"
            f'<td class="num">{mb.cert}</td>'
            f"<td>{_esc(mb.stalp)}</td>"
            f"<td>{_esc(mb.as_of_date.isoformat())}</td>"
            f"<td>{_esc(mb.label_faildate.isoformat())}</td>"
            f'<td class="num">{mb.score_rank:,} (best {mb.best_score_rank:,})</td>'
            f'<td class="num">{_esc(_fmt_pct(mb.equity_to_assets_pct, 2))}</td>'
            f'<td class="num">{_esc(_fmt_pct(mb.noncurrent_assets_to_assets_pct, 2))}</td>'
            f'<td class="num">{_esc(_fmt_pct(mb.roa, 2))}</td>'
            "</tr>"
        )

    sections: list[str] = [
        # (1) Headline
        '<header class="hero">'
        f"<h1>{_esc(headline)}</h1>"
        f'<p class="meta">{_esc(edition)} &middot; Latest as-of date: {_esc(result.as_of_date.isoformat())} '
        f"&middot; Label cutoff: {_esc(cutoff_txt)} &middot; "
        f"Completed backtest quarters: {bt.complete_quarters:,} ({bt.complete_rows:,} bank-quarters)</p>"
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
        "<th>Era</th><th class=\"num\">N</th><th class=\"num\">Quarters</th>"
        "<th class=\"num\">Failed</th><th class=\"num\">Caught</th><th class=\"num\">Caught %</th>"
        "<th class=\"num\">Lowest equity</th><th class=\"num\">Noncurrent / equity</th>"
        "<th class=\"num\">Distinct flagged</th><th class=\"num\">Reviews</th>"
        "<th class=\"num\">Extra reviews / bank</th><th class=\"num\">Median lead (d)</th>"
        "</tr></thead>"
        f"{_tbody(era_rows_html, 12, 'No data')}"
        "</table></div>"
        "</section>",
        # (3) What the model cannot see
        '<section class="card" id="run-risk-lens">'
        "<h2>What the model cannot see</h2>"
        f"<p><strong>{_esc(_lens_text(bt))}</strong></p>"
        "<p>The model learned from failures caused by bad loans. A deposit run is different: a bank can report "
        "good loans and profits while its bonds are worth less than its books say. Losses on bonds held to "
        "maturity are disclosed but not taken out of equity. The second check takes them out. It flags a bank "
        "when what is left is 2% of assets or less and at least half of its deposits are uninsured. Small "
        "banks that do not report uninsured deposits cannot be checked.</p>"
        "<h3>Failed bank case studies (last quarter before failure)</h3>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Bank</th><th class=\"num\">Cert</th><th>Last as-of</th><th>Failure date</th>"
        "<th class=\"num\">Lead (d)</th><th class=\"num\">Model rank</th>"
        "<th class=\"num\">Equity / assets</th><th class=\"num\">Adj. equity / assets</th>"
        "<th class=\"num\">Uninsured dep.</th><th>Run-risk</th><th>First run-risk date</th>"
        "</tr></thead>"
        f"{_tbody(case_rows_html, 11, 'No matching case studies')}"
        "</table></div>"
        "<h3>Run-risk flag volume and outcomes by year</h3>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Year</th><th class=\"num\">Assessable banks</th><th class=\"num\">Flagged banks</th>"
        "<th class=\"num\">Failed within 12m</th><th class=\"num\">Failed within 24m</th>"
        "</tr></thead>"
        f"{_tbody(rr_rows_html, 5, 'No data')}"
        "</table></div>"
        "</section>",
        # (4) How far to trust it
        '<section class="card" id="trust-and-limits">'
        "<h2>How far to trust it</h2>"
        "<h3>Observed 12-month failure frequency by score band</h3>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Score band</th><th class=\"num\">Bank-quarters (n)</th><th class=\"num\">Failures</th>"
        "<th class=\"num\">Mean score</th><th class=\"num\">Observed 12m rate</th>"
        "</tr></thead>"
        f"<tbody>{''.join(band_rows_html)}</tbody>"
        "</table></div>"
        "<h3>Expected versus actual failures (last quarter of each year)</h3>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Year</th><th>As-of date</th><th class=\"num\">Banks</th>"
        "<th class=\"num\">Expected (sum of scores)</th><th class=\"num\">Actual 12m failures</th>"
        "</tr></thead>"
        f"{_tbody(yearly_rows_html, 5, 'No data')}"
        "</table></div>"
        "<h3>Failures missed since 2014 (neither top 25 nor run-risk flag)</h3>"
        '<div class="table-wrap"><table>'
        "<thead><tr>"
        "<th>Bank</th><th class=\"num\">Cert</th><th>State</th><th>Last as-of</th>"
        "<th>Failure date</th><th class=\"num\">Model rank</th>"
        "<th class=\"num\">Equity / assets</th><th class=\"num\">Noncurrent / assets</th>"
        "<th class=\"num\">ROA</th>"
        "</tr></thead>"
        f"{_tbody(missed_rows_html, 9, 'None')}"
        "</table></div>"
        "<h3>Limits</h3>"
        '<ul class="limits">'
        f"<li>{_esc(_crisis_text(bt))}</li>"
        f"<li>{_esc(_simple_rule_text(bt))}</li>"
        "<li>Call report values are as amended today in public FDIC releases, not as first filed.</li>"
        "<li>The run-risk rule was designed after the 2023 regional bank failures and rests on few "
        "historical failures.</li>"
        "<li>Public quarterly ratios do not see unbooked fair-value losses on loan portfolios or "
        "deposit concentration by industry, venture client base, or depositor relationship.</li>"
        "<li>Failures caused by internal fraud or falsified statements are not visible in reported "
        "accounting ratios prior to discovery.</li>"
        "<li>This report is an analytical screening backtest; it is not a supervisory rating and "
        "not investment advice.</li>"
        "</ul>"
        "</section>",
    ]

    # (5) Private watchlist section: strictly omitted when `public` is True.
    if not public:
        watch_rows_html: list[str] = []
        for row in _iter_watchlist_rows(result.watchlist):
            tier = str(row.get("tier", "monitor"))
            badge_cls = "badge-review" if tier == "review" else "badge-monitor"
            change_txt = _fmt_rank_change(row.get("rank_change"), row.get("new_on_list"))
            standout_txt = str(row.get("standout") or "—")
            watch_rows_html.append(
                "<tr>"
                f"<td>{_esc(row.get('name', ''))}</td>"
                f"<td>{_esc(row.get('stalp', ''))}</td>"
                f'<td class="num">{_esc(_fmt_assets_thousands(row.get("asset")))}</td>'
                f'<td><span class="badge {badge_cls}">{_esc(tier)}</span> '
                f"{_esc(row.get('flagged_by', ''))}</td>"
                f'<td class="num">{int(row["score_rank"]):,}</td>'
                f'<td class="num">{_esc(change_txt)}</td>'
                f"<td>{_esc(standout_txt)}</td>"
                "</tr>"
            )
        sections.insert(
            1,
            '<section class="card" id="current-watchlist">'
            f"<h2>This quarter's watchlist ({_esc(result.as_of_date.isoformat())})</h2>"
            "<p class=\"muted\">Review: model rank 1&ndash;25, or flagged by the hidden-loss check. Monitor: rank "
            "26&ndash;100. Standout lists where the bank is among the worst 5% of banks its size; it does not "
            "explain the model score.</p>"
            '<div class="table-wrap"><table>'
            "<thead><tr>"
            "<th>Name</th><th>State</th><th class=\"num\">Assets</th><th>Flagged by</th>"
            "<th class=\"num\">Rank</th><th class=\"num\">Change</th><th>Standout</th>"
            "</tr></thead>"
            f"{_tbody(watch_rows_html, 7, 'No flagged banks')}"
            "</table></div>"
            "</section>"
        )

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
