"""Score sealed watchlists against the failures that happened afterwards.

The rules were fixed before the first outcome: docs/experiments/2026-12-30-scoring-the-sealed-list.md.
Only failed banks are named in the results, so they can be published.
"""

from __future__ import annotations

import html
import json
from dataclasses import asdict, dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledgerflow.watch import seal
from ledgerflow.watch.backtest import EQUITY_FLOOR_PCT
from ledgerflow.watch.watchlist import MONITOR_RANK_CUTOFF, REVIEW_RANK_CUTOFF

if TYPE_CHECKING:
    import pandas as pd

WINDOW_DAYS = 365
SETTLE_DAYS = 30
MIN_FAILURES_FOR_CONCLUSION = 20
TRACK_RECORD_JSON = "track_record.json"
TRACK_RECORD_HTML = "track-record.html"


@dataclass(frozen=True)
class FailedBank:
    """One failure inside a sealed quarter's window. Failed banks may be named in public."""

    cert: int
    name: str
    failure_date: str
    days_after_list: int
    rank: int | None  # None: the bank was not scored
    chance_pct: float | None
    result: str  # review, monitor, not listed, not scored
    in_model_top_25: bool
    in_lowest_equity_25: bool
    in_most_bad_assets_25: bool


@dataclass(frozen=True)
class QuarterResult:
    as_of_date: str
    window_ends: str
    failures_known_through: str
    status: str  # open, final
    banks_scored: int
    banks_to_review: int
    expected_failures: float
    expected_low: int
    expected_high: int
    final_after: str
    failed: tuple[FailedBank, ...]

    @property
    def caught(self) -> int:
        return sum(f.result == "review" for f in self.failed)


def expected_range(chances: Any, coverage: float = 0.95) -> tuple[int, int]:
    """Range of failures that holds `coverage` of the probability when each bank fails independently."""
    import numpy as np

    dist = np.array([1.0])
    for p in np.asarray(chances, dtype=float):
        if p > 0:
            dist = np.convolve(dist, [1.0 - p, p])
            if len(dist) > 400:  # far tail of a sum that stays small
                dist = dist[:400]
    cumulative = np.cumsum(dist)
    tail = (1.0 - coverage) / 2.0
    return int(np.searchsorted(cumulative, tail)), int(np.searchsorted(cumulative, 1.0 - tail))


def failures_in_window(failures: pd.DataFrame, as_of: date) -> pd.DataFrame:
    """First FAILURE record per certificate inside the window after `as_of`."""
    import pandas as pd

    f = failures.loc[(failures["restype"].astype(str) == "FAILURE") & failures["cert"].notna()].copy()
    f["faildate"] = pd.to_datetime(f["faildate"]).dt.date
    inside = f["faildate"].map(lambda d: as_of < d <= as_of + timedelta(days=WINDOW_DAYS)).astype(bool)
    f = f.loc[inside]
    f["cert"] = f["cert"].astype(int)
    return f.sort_values(["faildate", "cert"]).drop_duplicates("cert")


def score_quarter(banks: pd.DataFrame, failures: pd.DataFrame, as_of: date, known_through: date) -> QuarterResult:
    """Apply the fixed rules to one sealed table of all scored banks."""
    cert = banks["fdic_cert"].astype(int)
    rank = banks["rank"].astype(int)
    flagged = banks["flagged_by_hidden_loss_check"].astype(bool)
    equity = banks["equity_to_assets_pct"].astype(float)
    bad = banks["bad_assets_to_assets_pct"].astype(float)
    ratio = bad / equity.where(~(equity <= 0), EQUITY_FLOOR_PCT)
    table = banks.assign(cert=cert, ratio=ratio, equity=equity)
    n = REVIEW_RANK_CUTOFF
    low_equity = set(table.sort_values(["equity", "cert"], na_position="last")["cert"].head(n))
    bad_assets = set(table.sort_values(["ratio", "cert"], ascending=[False, True], na_position="last")["cert"].head(n))
    by_cert = {
        c: (r, chance, f)
        for c, r, chance, f in zip(
            cert, rank, banks["chance_of_failing_within_12_months_pct"].astype(float), flagged, strict=True
        )
    }

    failed = []
    for row in failures_in_window(failures, as_of).itertuples():
        found = by_cert.get(row.cert)
        if found is None:
            result = "not scored"
        elif found[0] <= REVIEW_RANK_CUTOFF or found[2]:
            result = "review"
        elif found[0] <= MONITOR_RANK_CUTOFF:
            result = "monitor"
        else:
            result = "not listed"
        failed.append(
            FailedBank(
                cert=int(row.cert),
                name=str(row.name),
                failure_date=row.faildate.isoformat(),
                days_after_list=(row.faildate - as_of).days,
                rank=int(found[0]) if found else None,
                chance_pct=float(found[1]) if found else None,
                result=result,
                in_model_top_25=bool(found and found[0] <= n),
                in_lowest_equity_25=row.cert in low_equity,
                in_most_bad_assets_25=row.cert in bad_assets,
            )
        )

    window_ends = as_of + timedelta(days=WINDOW_DAYS)
    chances = banks["chance_of_failing_within_12_months_pct"].astype(float) / 100
    low, high = expected_range(chances)
    return QuarterResult(
        as_of_date=as_of.isoformat(),
        window_ends=window_ends.isoformat(),
        failures_known_through=known_through.isoformat(),
        status="final" if known_through > window_ends + timedelta(days=SETTLE_DAYS) else "open",
        banks_scored=len(banks),
        banks_to_review=int(((rank <= n) | flagged).sum()),
        expected_failures=round(float(chances.sum()), 2),
        expected_low=low,
        expected_high=high,
        final_after=(window_ends + timedelta(days=SETTLE_DAYS)).isoformat(),
        failed=tuple(failed),
    )


def summarize(quarters: list[QuarterResult]) -> dict[str, Any]:
    """All sealed quarters together, each failed bank once. Only final quarters support a conclusion."""

    banks: dict[int, list[tuple[QuarterResult, FailedBank]]] = {}
    for q in quarters:
        for f in q.failed:
            banks.setdefault(f.cert, []).append((q, f))

    def pooled(final_only: bool) -> dict[str, int]:
        # A bank waits until every list that could have caught it is final. Otherwise it could count as missed first and as
        # caught later.
        hits = [[f for _, f in h] for h in banks.values() if not final_only or all(q.status == "final" for q, _ in h)]
        return {
            "failed_banks": len(hits),
            "caught": sum(any(f.result == "review" for f in h) for h in hits),
            "model_top_25": sum(any(f.in_model_top_25 for f in h) for h in hits),
            "lowest_equity_25": sum(any(f.in_lowest_equity_25 for f in h) for h in hits),
            "most_bad_assets_25": sum(any(f.in_most_bad_assets_25 for f in h) for h in hits),
        }

    final = pooled(final_only=True)
    if final["failed_banks"] < MIN_FAILURES_FOR_CONCLUSION:
        conclusion = (
            f"No conclusion yet: {final['failed_banks']} failed banks in final quarters, "
            f"{MIN_FAILURES_FOR_CONCLUSION} are needed."
        )
    elif final["model_top_25"] > max(final["lowest_equity_25"], final["most_bad_assets_25"]):
        conclusion = "The model caught more failed banks than both simple ratios with the same number of reviews."
    else:
        conclusion = "A simple ratio did as well as the model or better. Use the simple ratio."
    return {"all_quarters": pooled(final_only=False), "final_quarters": final, "conclusion": conclusion}


def score_sealed(
    lists_dir: Path, public_dir: Path, failures: pd.DataFrame, known_through: date
) -> tuple[list[QuarterResult], list[str]]:
    """Score every sealed quarter whose private files are kept and unchanged; explain the others."""
    import pandas as pd

    quarters: list[QuarterResult] = []
    problems: list[str] = []
    for entry in seal.read_forecasts(public_dir):
        day = entry["as_of_date"]
        watchlist, all_banks = (
            next((p for p in (lists_dir / seal.SEALED_DIR / name, lists_dir / name) if p.exists()), lists_dir / name)
            for name in (f"watchlist_{day}.csv", f"all_banks_{day}.csv")
        )
        missing = [p.name for p in (watchlist, all_banks) if not p.exists()]
        if missing:
            problems.append(f"{day}: not scored, missing {', '.join(missing)}")
        elif seal.file_sha256(watchlist) != entry["watchlist_sha256"]:
            problems.append(f"{day}: not scored, {watchlist.name} differs from its published fingerprint")
        elif "all_banks_sha256" not in entry:
            problems.append(f"{day}: not scored, {all_banks.name} was never sealed")
        elif seal.file_sha256(all_banks) != entry["all_banks_sha256"]:
            problems.append(f"{day}: not scored, {all_banks.name} differs from its published fingerprint")
        else:
            quarters.append(score_quarter(pd.read_csv(all_banks), failures, date.fromisoformat(day), known_through))
    return quarters, problems


def to_public_dict(quarters: list[QuarterResult], problems: list[str]) -> dict[str, Any]:
    rows = [{**asdict(q), "failed": [asdict(f) for f in q.failed], "caught": q.caught} for q in quarters]
    return {"quarters": rows, "not_scored": problems, "summary": summarize(quarters)}


def _quarter_text(q: QuarterResult) -> str:
    if q.failures_known_through <= q.as_of_date:
        return (
            f"Not started. Failures count after {q.as_of_date} and until {q.window_ends}. Bank reports are published up to five "
            "weeks before that day, so the list can be sealed early."
        )
    if q.status == "open":
        return (
            f"Open. {len(q.failed)} failures known by {q.failures_known_through}. Failures count until {q.window_ends}, and the "
            f"result is final when data loaded after {q.final_after} is in. Until then this is not a result."
        )
    hit = q.expected_low <= len(q.failed) <= q.expected_high
    count = "inside" if hit else "outside"
    return (
        f"{q.caught} of {len(q.failed)} failed banks were on the review list. The number of failures was {count} the "
        f"expected range of {q.expected_low} to {q.expected_high}."
    )


def _commit_link(commit: str | None) -> str:
    if not commit:
        return "-"
    short = html.escape(commit[:7])
    return f'<a href="https://github.com/sentilaso1/LedgerFlow/tree/{html.escape(commit)}"><code>{short}</code></a>'


def _check_html(public_dir: Path | None) -> str:
    """How an outsider can check a sealed list without seeing it."""
    entries = seal.read_forecasts(public_dir) if public_dir is not None else []
    rows = "".join(
        f"<tr><td>{html.escape(e['as_of_date'])}</td><td>{html.escape(name)}</td><td><code>{html.escape(e[key])}</code></td>"
        f"<td>{_commit_link(e.get('code_commit'))}</td></tr>"
        for e in reversed(entries)
        for name, key in (("banks to review and watch", "watchlist_sha256"), ("all banks scored", "all_banks_sha256"))
        if key in e
    )
    if not rows:
        return ""
    return (
        "<section><h2>Check it yourself</h2><p>The lists name banks that are still open, so they stay private and there is no date "
        "for publishing them. You do not have to trust that: the lists are made from public data by public code. Until the next "
        "quarter is out, you can rebuild the newest list: check out the code version in the table and run "
        '<a href="https://github.com/sentilaso1/LedgerFlow#run-it">one command</a>. The SHA-256 of your file should equal the one '
        "below, unless the FDIC has corrected a report since. Newer code can give another list, because the model is improved "
        "over time; a sealed list never changes. On 2026-12-31 an "
        '<a href="https://github.com/sentilaso1/LedgerFlow/actions/workflows/fresh-install.yml">empty machine at GitHub</a> '
        "rebuilt the list of 2026-12-29 and got the same fingerprint for the banks to review and watch.</p>"
        '<div class="wrap"><table><thead><tr><th>List of</th><th>File</th><th>SHA-256</th><th>Code version</th></tr></thead>'
        f"<tbody>{rows}</tbody></table></div><p>A fingerprint shows that a list did not change. It does not show that the list is "
        "good, or that the method was chosen without knowing past failures.</p></section>"
    )


def render(quarters: list[QuarterResult], problems: list[str], public_dir: Path | None = None) -> str:
    """Public page. It names failed banks only."""
    e = html.escape
    parts = []
    for q in reversed(quarters):
        rows = "".join(
            f"<tr><td>{e(f.name)}</td><td>{f.cert}</td><td>{f.failure_date}</td><td>{f.days_after_list}</td>"
            f"<td>{'-' if f.rank is None else format(f.rank, ',')}</td>"
            f"<td>{'-' if f.chance_pct is None else f'{f.chance_pct:.3g}%'}</td><td>{e(f.result)}</td></tr>"
            for f in q.failed
        ) or '<tr><td colspan="7">None so far</td></tr>'
        parts.append(
            f"<section><h2>List of {q.as_of_date}</h2><p><strong>{e(_quarter_text(q))}</strong></p>"
            f"<p>{q.banks_scored:,} banks scored, {q.banks_to_review} on the review list: the 25 riskiest by the model, and any other bank "
            f"flagged by the hidden-loss check. The estimates add up to "
            f"{q.expected_failures:.1f} failures; if each bank failed independently, 95% of the time the count would be "
            f"{q.expected_low} to {q.expected_high}. Banks do not fail independently, and in a crisis such a count is far too low, so "
            "do not plan with it.</p>"
            '<div class="wrap"><table><thead><tr><th>Failed bank</th><th>Cert</th><th>Failed on</th>'
            "<th>Days after the list</th><th>Rank</th><th>Estimated chance</th><th>Where it was</th></tr></thead>"
            f"<tbody>{rows}</tbody></table></div></section>"
        )
    if problems:
        parts.append("<section><h2>Not scored</h2><ul>" + "".join(f"<li>{e(p)}</li>" for p in problems) + "</ul></section>")
    summary = summarize(quarters)
    total = summary["final_quarters"]
    parts.append(
        f"<section><h2>All quarters with a final result together</h2><p><strong>{e(summary['conclusion'])}</strong></p>"
        f"<p>Failed banks: {total['failed_banks']}. On the review list: {total['caught']}. With 25 reviews each: model "
        f"{total['model_top_25']}, lowest equity {total['lowest_equity_25']}, most bad assets to equity "
        f"{total['most_bad_assets_25']}.</p></section>"
    )
    return (
        '<!DOCTYPE html>\n<html lang="en"><head><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width, initial-scale=1"><title>Bank watchlist: track record</title><style>'
        ":root{color-scheme:light dark}body{font:15px/1.55 system-ui,sans-serif;max-width:860px;margin:0 auto;"
        "padding:1.5rem 1rem 3rem}h1{font-size:1.45rem}h2{font-size:1.15rem}section{border-top:1px solid #8886;"
        "padding-top:.5rem;margin-top:1.25rem}.wrap{overflow-x:auto}table{border-collapse:collapse;width:100%;"
        "font-size:.9rem}code{overflow-wrap:anywhere}th,td{text-align:left;padding:.4rem .6rem;border-bottom:1px solid #8886}</style></head><body>"
        "<h1>Did the sealed lists catch the banks that failed?</h1>"
        "<p>Every quarter's list is fixed before its outcomes are known. Its fingerprint is public, so a later change would "
        "show. A year later the list is compared with the failures the FDIC reports, by rules "
        '<a href="https://github.com/sentilaso1/LedgerFlow/blob/main/docs/experiments/2026-12-30-scoring-the-sealed-list.md">'
        "written before the first outcome</a>. Misses are shown like catches. Banks that did not fail are not named.</p>"
        f"{_check_html(public_dir)}{''.join(parts)}"
        '<p><a href="index.html">Backtest on past failures</a></p></body></html>\n'
    )


def write_public(public_dir: Path, quarters: list[QuarterResult], problems: list[str]) -> tuple[Path, Path]:
    public_dir.mkdir(parents=True, exist_ok=True)
    data, page = public_dir / TRACK_RECORD_JSON, public_dir / TRACK_RECORD_HTML
    payload = json.dumps(to_public_dict(quarters, problems), indent=2) + "\n"
    data.write_text(payload, encoding="utf-8", newline="\n")
    page.write_text(render(quarters, problems, public_dir), encoding="utf-8", newline="\n")
    return data, page
