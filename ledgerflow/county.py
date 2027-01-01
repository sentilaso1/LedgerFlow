"""Data of the county page: who books deposits in a county, every June since 1994, and which of these banks failed.

python -m ledgerflow.county export   reads the published tables and writes docs/county/source (in git, a few megabytes)
python -m ledgerflow.county build    makes one small file per county from it; the docs workflow does this, without a warehouse

Everything here is a public record of the FDIC. Scores and watchlists are never read: the page gives no opinion on any bank.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SOURCE_DIR = ROOT / "docs" / "county" / "source"
DATA_DIR = ROOT / "docs" / "county" / "data"
DEPOSITS_TABLE = "marts.fct_county_bank_deposits"
FAILURES_TABLE = "marts.fct_bank_failure"
OFFICES_TABLE = "silver.fdic_branches"
DEPOSITS_FILE, FAILURES_FILE, CITIES_FILE = "deposits.parquet", "failures.parquet", "cities.parquet"
FIRST_JUNE = 1994
COLUMNS = ("year", "county_fips", "county_name", "state", "cert", "bank_name", "branches", "main_office_here", "deposits_usd_k")


def export(catalog: Any, out_dir: Path = SOURCE_DIR) -> dict[str, int]:
    """Copy the two tables at their current snapshot, sorted so that the files stay small."""
    import pandas as pd

    def read(table: str, fields: tuple[str, ...]) -> pd.DataFrame:
        return catalog.load_table(table).scan(selected_fields=fields).to_arrow().to_pandas()

    held = read(DEPOSITS_TABLE, COLUMNS).sort_values(["county_fips", "cert", "year"], ignore_index=True)
    held["deposits_usd_k"] = held["deposits_usd_k"].astype("int64")
    held = held.astype({"year": "int16", "cert": "int32", "branches": "int32"})
    for name in ("county_fips", "county_name", "state", "bank_name"):
        held[name] = held[name].astype("category")
    failed = read(FAILURES_TABLE, ("cert", "name", "faildate", "restype", "bidname"))
    failed["faildate"] = pd.to_datetime(failed["faildate"])
    failed = failed[(failed["restype"] == "FAILURE") & failed["cert"].notna() & (failed["faildate"] >= f"{FIRST_JUNE}-07-01")]
    failed = failed.sort_values(["faildate", "cert"]).drop_duplicates("cert").drop(columns="restype").reset_index(drop=True)
    failed["cert"] = failed["cert"].astype("int32")
    out_dir.mkdir(parents=True, exist_ok=True)
    held.to_parquet(out_dir / DEPOSITS_FILE, index=False, compression="zstd", compression_level=19)
    failed.to_parquet(out_dir / FAILURES_FILE, index=False)
    offices = catalog.load_table(OFFICES_TABLE).scan(
        row_filter=f"year == {int(held['year'].max())}", selected_fields=("citybr", "stalpbr", "county_fips")
    )
    cities = counties_of_cities(offices.to_arrow().to_pandas().itertuples(index=False, name=None))
    pd.DataFrame(cities, columns=["city", "state", "counties"]).to_parquet(out_dir / CITIES_FILE, index=False, compression="zstd")
    return {"rows": len(held), "failures": len(failed), "cities": len(cities)}


def counties_of_cities(offices: Iterable[tuple[str, str, int | str]]) -> list[list[Any]]:
    """[city, state, counties] from one (city, state, county) per bank office; the city with most offices first.

    The city is the one of the postal address, so it can reach into a neighbouring county. A county counts from a tenth of
    the offices on, three at most.
    """
    found: dict[tuple[str, str], Counter[str]] = {}
    for city, state, fips in offices:
        if isinstance(city, str) and city.strip():
            found.setdefault((" ".join(city.split()).title(), state), Counter())[str(fips).zfill(5)] += 1
    ordered = sorted(found.items(), key=lambda item: (-item[1].total(), item[0]))
    return [
        [city, state, [fips for fips, n in counts.most_common(3) if 10 * n >= counts.total()]] for (city, state), counts in ordered
    ]


def june_before(day: pd.Timestamp) -> int:
    """Year of the last June 30 before `day`."""
    return day.year - (day.month < 7)


def pack(rows: Iterable[tuple], failed: dict[int, tuple[str, str]]) -> dict[str, Any]:
    """One county. `years`: {year: [[bank, deposits, branches, main office], ...]} largest first; `banks`: [cert, name].

    `failed`: {cert: [day, buyer]} of the banks that ever had an office here and failed later. No buyer: an empty text.
    """
    banks: dict[tuple[int, str], int] = {}
    years: dict[str, list[list[int]]] = {}
    for year, cert, name, deposits, branches, main in rows:
        place = banks.setdefault((int(cert), name), len(banks))
        years.setdefault(str(year), []).append([place, int(deposits), int(branches), int(main)])
    here = {cert for cert, _ in banks}
    return {
        "banks": [list(key) for key in banks],
        "years": years,
        "failed": {str(cert): list(failed[cert]) for cert in sorted(here) if cert in failed},
    }


def build(source_dir: Path = SOURCE_DIR, out_dir: Path = DATA_DIR) -> dict[str, int]:
    import pandas as pd

    held = pd.read_parquet(source_dir / DEPOSITS_FILE)
    fails = pd.read_parquet(source_dir / FAILURES_FILE)
    failed = {
        int(r.cert): (r.faildate.date().isoformat(), r.bidname.strip() if isinstance(r.bidname, str) and r.bidname.strip() != "0" else "")
        for r in fails.itertuples()
    }
    for name in ("county_fips", "county_name", "state", "bank_name"):
        held[name] = held[name].astype(str)
    held = held.sort_values(["county_fips", "year", "deposits_usd_k", "cert"], ascending=[True, True, False, True])
    out_dir.mkdir(parents=True, exist_ok=True)
    fields = ["year", "cert", "bank_name", "deposits_usd_k", "branches", "main_office_here"]
    index = []
    for fips, part in held.groupby("county_fips", sort=True):
        county = pack(part[fields].itertuples(index=False, name=None), failed)
        text = json.dumps(county, separators=(",", ":"), ensure_ascii=False)
        (out_dir / f"{fips}.json").write_text(text, encoding="utf-8", newline="\n")
        last = part[part["year"] == part["year"].max()]
        index.append([fips, last["county_name"].iloc[0], last["state"].iloc[0], int(last["year"].iloc[0]), int(last["deposits_usd_k"].sum())])
    newest = int(held["year"].max())
    head = {"newest": newest, "oldest": int(held["year"].min()), "counties": index}
    (out_dir / "index.json").write_text(json.dumps(head, separators=(",", ":"), ensure_ascii=False), encoding="utf-8", newline="\n")
    known = {row[0] for row in index}
    cities = [
        [city, state, here]
        for city, state, counties in pd.read_parquet(source_dir / CITIES_FILE).itertuples(index=False, name=None)
        if (here := [fips for fips in counties if fips in known])
    ]
    (out_dir / "cities.json").write_text(json.dumps(cities, separators=(",", ":"), ensure_ascii=False), encoding="utf-8", newline="\n")
    return {"counties": len(index), "rows": len(held), "cities": len(cities)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.county", description=__doc__)
    parser.add_argument("command", choices=("export", "build"))
    args = parser.parse_args(argv)
    if args.command == "export":
        from ledgerflow.ingest import load_settings
        from ledgerflow.ingest.bronze import connect

        done = export(connect(load_settings()))
    else:
        done = build()
    print(f"[county] {args.command}: " + ", ".join(f"{value:,} {name}" for name, value in done.items()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
