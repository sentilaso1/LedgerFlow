"""Feasibility for docs/experiments/2026-12-31-bank-parent-links.md: how many banks can be tied to a listed parent by name?

Usage: python scripts/experiments/bank_parent_links.py
Prints totals, and names of failed banks only.
"""

from __future__ import annotations

import json
import os
import re

import pandas as pd

DROP = {"INC", "INCORPORATED", "CORP", "CORPORATION", "CO", "COMPANY", "COMPANIES", "LTD", "LIMITED", "LLC", "LP", "PLC", "THE", "NEW", "DE", "MD"}
SHORT = {"BANCORPORATION": "BANCORP", "BANCSHARES": "BANCSHARES", "BANKSHARES": "BANCSHARES", "FINL": "FINANCIAL", "GRP": "GROUP", "HOLDINGS": "HOLDING",
         "HLDG": "HOLDING", "BCORP": "BANCORP", "BSHRS": "BANCSHARES", "SVC": "SERVICES", "SVCS": "SERVICES", "FST": "FIRST", "NAT": "NATIONAL",
         "NATL": "NATIONAL", "CMTY": "COMMUNITY", "BK": "BANK", "BC": "BANCORP", "FC": "FINANCIAL"}
CASES = {24735: "Silicon Valley Bank", 57053: "Signature", 59017: "First Republic", 32633: "Washington Mutual", 29730: "IndyMac"}


def plain(name: str | None) -> str:
    words = re.sub(r"[^A-Z0-9 ]", "", re.sub(r"[/&.-]", " ", (name or "").upper())).split()
    return " ".join(SHORT.get(w, w) for w in words if w not in DROP)


def query(sql: str) -> pd.DataFrame:
    from trino.dbapi import connect

    cur = connect(host=os.getenv("TRINO_HOST", "127.0.0.1"), port=int(os.getenv("TRINO_PORT", "8080")), user="engineer").cursor()
    cur.execute(sql)
    rows = cur.fetchall()
    return pd.DataFrame(rows, columns=[c[0] for c in cur.description])


def main() -> None:
    banks = query("""select try_cast(cert as integer) as cert, name, namehcr, rssdhcr, try_cast(asset as double) as asset, active, cbsa_no, stcnty
                     from iceberg.bronze.fdic_institutions""")
    companies = query("""select s.cik, s.name, s.tickers, s.former_names, s.sic, c.has_financial_facts
                         from iceberg.silver.sec_submissions s join iceberg.marts.dim_company c on c.cik = s.cik
                         where s.entity_type = 'operating' or s.tickers <> '' or c.has_financial_facts""")
    companies["tickers"] = companies.tickers.fillna("")
    listed, any_filer = {}, {}
    for r in companies.itertuples():
        names = {r.name, *(f.get("name") for f in json.loads(r.former_names if isinstance(r.former_names, str) else "[]"))}
        for key in {plain(n) for n in names} - {""}:
            any_filer.setdefault(key, set()).add(r.cik)
            if r.tickers:
                listed.setdefault(key, set()).add(r.cik)
    banks["namehcr"] = banks.namehcr.fillna("")
    banks["parent"] = banks.namehcr.map(plain)
    for label, book in (("listed", listed), ("filer", any_filer)):
        banks[label] = [len(book.get(p, ())) if p else 0 for p in banks.parent]
    open_ = banks[banks.active == "1"]
    total = open_.asset.sum()
    print(f"open banks {len(open_):,}, with a parent name {(open_.parent != '').mean():.0%}, with a metro area {open_.cbsa_no.fillna('0').ne('0').mean():.0%}, "
          f"with a county {open_.stcnty.fillna('0').ne('0').mean():.0%}")
    for label, text in (("listed", "parent matches one company with a ticker"), ("filer", "parent matches one SEC filer")):
        one = open_[open_[label] == 1]
        print(f"  {text}: {len(one):,} banks, {one.asset.sum() / total:.0%} of all assets; name fits several companies: {(open_[label] > 1).sum()}")
    large = open_[open_.asset >= 1e7]
    print(f"  banks above $10 billion: {len(large)}, of them with one listed parent {(large.listed == 1).sum()}")
    for cert, label in CASES.items():
        row = banks[banks.cert == cert]
        if row.empty:
            print(f"  {label}: not found")
            continue
        r = row.iloc[0]
        found = f"SEC filers with that name {r.filer}" if r.parent else "nothing to compare"
        print(f"  {label}: parent in FDIC data {r.namehcr or 'none'!r}, {found}")


if __name__ == "__main__":
    main()
