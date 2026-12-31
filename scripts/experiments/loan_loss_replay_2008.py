"""If borrowers stop paying, which bank runs out of equity first? Rules: docs/experiments/2027-01-01-loan-loss-replay-2008.md.

Usage: python scripts/experiments/loan_loss_replay_2008.py --cache DIR
Downloads public FDIC reports into DIR once. Names only failed banks.
"""

from __future__ import annotations

import argparse
import json
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd
from county_exposure import query

TYPES = {
    "construction": ("LNRECONS", "NTRECONS"),
    "homes": ("LNRERES", "NTRERES"),
    "apartments": ("LNREMULT", "NTREMULT"),
    "commercial property": ("LNRENRES", "NTRENRES"),
    "farmland": ("LNREAG", "NTREAG"),
    "business": ("LNCI", "NTCI"),
    "cards": ("LNCRCD", "NTCRCD"),
    "other consumer": ("LNCONOTH", "NTCONOTH"),
}
FIELDS = ["CERT", "REPDTE", "ASSET", "EQTOT", "LNLSGR", "LNATRES", "NTLNLS", *[f for pair in TYPES.values() for f in pair]]
EQUITY_LINE = 0.02
FIRST_DAY = pd.Timestamp("2007-12-29")  # both tests ask for the failures of the crisis years
LAST_DAY = pd.Timestamp("2010-12-31")
TESTS = {"2007-12-29": "20070930", "2006-12-29": "20060930"}
NAMED = {32633: "Washington Mutual", 29730: "IndyMac", 30968: "Downey Savings", 32247: "BankUnited", 13693: "Corus Bank", 9609: "Colonial Bank", 35469: "Integrity Bank"}


def report(cache: Path, quarter: str) -> pd.DataFrame:
    file = cache / f"{quarter}.csv"
    if not file.exists():
        rows: list[dict] = []
        total = 1
        while len(rows) < total:
            params = {"filters": f"REPDTE:{quarter}", "fields": ",".join(FIELDS), "limit": 5000, "offset": len(rows), "sort_by": "CERT", "format": "json"}
            request = urllib.request.Request("https://api.fdic.gov/banks/financials?" + urllib.parse.urlencode(params), headers={"User-Agent": "ledgerflow-research"})
            with urllib.request.urlopen(request, timeout=90) as response:
                page = json.load(response)
            total = page["meta"]["total"]
            if not page["data"]:
                raise RuntimeError(f"{quarter}: {len(rows)} of {total} rows")
            rows += [r["data"] for r in page["data"]]
            time.sleep(0.3)
        pd.DataFrame(rows)[FIELDS].to_csv(file, index=False)
    return pd.read_csv(file, usecols=FIELDS).set_index("CERT").astype(float)


def by_type(frame: pd.DataFrame, column: int) -> pd.DataFrame:
    """Balances (0) or net charge-offs (1) by loan type; whatever is not reported on its own is in `rest`."""
    out = pd.DataFrame({name: frame[fields[column]] for name, fields in TYPES.items()})
    out["farmland"] = out.farmland.fillna(0)
    out["rest"] = frame[("LNLSGR", "NTLNLS")[column]] - out.sum(axis=1, skipna=False)
    return out


def loss_rates(cache: Path) -> pd.Series:
    rates = 0
    for quarter in ("19911231", "19921231"):
        frame = report(cache, quarter)
        lost, held = by_type(frame, 1), by_type(frame, 0)
        both = lost.notna().all(axis=1) & held.notna().all(axis=1)
        rates = rates + lost[both].sum() / held[both].sum()
    return rates


def breaking_points(frame: pd.DataFrame, rates: pd.Series) -> pd.DataFrame:
    held = by_type(frame, 0)
    out = pd.DataFrame({"loss": (held * rates).sum(axis=1, skipna=False), "loans": frame.LNLSGR})
    out["room"] = frame.EQTOT + frame.LNATRES - EQUITY_LINE * frame.ASSET
    out["point"] = np.where(out.loss > 0, out.room / out.loss.where(out.loss > 0), np.inf)
    out["construction"] = frame.LNRECONS / (frame.EQTOT + frame.LNATRES)
    out.loc[(frame.EQTOT + frame.LNATRES) <= 0, "construction"] = np.inf
    return out[held.notna().all(axis=1) & out.room.notna()]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache", type=Path, required=True)
    parser.add_argument("--first-rules", action="store_true", help="leave out banks that do not report farmland loans, as in the first text of the rules")
    args = parser.parse_args()
    cache = args.cache
    cache.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda q: report(cache, q), ["19911231", "19921231", *TESTS.values(), "20081231", "20091231", "20101231"]))

    rates = loss_rates(cache)
    print("two-year loss rates: " + ", ".join(f"{k} {100 * v:.2f}%" for k, v in rates.items()))

    fails = query("select cert, min(faildate) as faildate from iceberg.marts.fct_bank_failure where restype = 'FAILURE' and cert is not null and faildate >= date '2007-12-30' group by cert")
    fails = pd.to_datetime(fails.set_index(fails.cert.astype(int)).faildate)
    inputs = query("""select f.cert, cast(f.as_of_date as varchar) as day, cast(f.feature_report_date as varchar) as report, f.equity_to_assets_pct, f.rbcrwaj, s.score
                      from iceberg.ds.bank_failure_features f left join iceberg.ds.bank_watch_scores s on s.cert = f.cert and s.as_of_date = f.as_of_date
                      where f.as_of_date in (date '2006-12-29', date '2007-12-29')""")
    found: dict[str, float] = {}
    for day, quarter in TESTS.items():
        d = inputs[inputs.day == day]
        d = d.set_index(d.cert.astype(int))
        in_quarter = d.report.str.replace("-", "") == quarter
        figures = report(cache, quarter)
        points = breaking_points(figures[figures.LNREAG.notna()] if args.first_rules else figures, rates)
        t = d[in_quarter].join(points, how="inner")
        window = fails[(fails > FIRST_DAY) & (fails <= LAST_DAY)]
        t["failed"] = t.index.isin(window.index)
        size = int(np.ceil(len(t) / 10))
        print(f"\n{day}: {len(d):,} banks, {len(t):,} with every figure, list of {size}; {len(window)} failures up to 2010, {t.failed.sum()} of them assessed")
        orders = {"breaking point": t.point, "equity to assets": t.equity_to_assets_pct.astype(float), "risk-based capital": t.rbcrwaj.astype(float), "construction loans": -t.construction, "watchlist score": -t.score.astype(float)}
        for name, order in orders.items():
            weakest = order.sort_values(kind="mergesort").index[:size]
            count = t.failed[weakest].sum()
            found[f"{day} {name}"] = count
            print(f"  {name:20} finds {count:4} of {t.failed.sum()} ({count / t.failed.sum():.1%}); {size - count} of the list did not fail; no value for {order.isna().sum()}")
        rank = t.point.rank(method="first")
        for cert, name in NAMED.items():
            if cert in t.index:
                print(f"    {name}: breaking point {t.point[cert]:.2f}, rank {rank[cert]:.0f} of {len(t)} ({'in' if rank[cert] <= size else 'NOT in'} the weakest tenth), failed {fails[cert].date()}")
            else:
                print(f"    {name}: not assessed")
        found[f"{day} n"] = t.failed.sum()
        print("    breaking point, weakest tenth ends at %.2f; median %.2f" % (t.point.sort_values().iloc[size - 1], t.point.median()))

    figures = report(cache, "20070930")
    before = breaking_points(figures[figures.LNREAG.notna()] if args.first_rules else figures, rates)
    real = sum(report(cache, q).NTLNLS for q in ("20081231", "20091231", "20101231"))  # only banks present in all three
    both = before.join(real.rename("real"), how="inner").dropna()
    both = both[both.loans > 0]
    link = (both.loss / both.loans).corr(both.real / both.loans, method="spearman")
    print(f"\n{len(both):,} banks reporting to the end of 2010: rank correlation {link:.3f}; real losses {both.real.sum() / both.loss.sum():.2f} times those of 1991 and 1992")

    main_day, early = TESTS
    n, mine = found[f"{main_day} n"], found[f"{main_day} breaking point"]
    others = {k.removeprefix(main_day + " "): v for k, v in found.items() if k.startswith(main_day) and not k.endswith((" n", "breaking point"))}
    best = max(others, key=others.get)
    print(f"1. {mine / n:.1%}, needed 50%: {mine >= 0.5 * n}")
    print(f"2. {mine} against {others[best]} by {best}, needed {1.1 * others[best]:.1f}: {mine >= 1.1 * others[best]}")
    print(f"3. {found[early + ' breaking point'] / found[early + ' n']:.1%}, needed 40%: {found[early + ' breaking point'] >= 0.4 * found[early + ' n']}")
    print(f"4. {link:.3f}, needed 0.3: {link >= 0.3}")


if __name__ == "__main__":
    main()
