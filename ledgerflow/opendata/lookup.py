"""Files of the company lookup page: one index and 100 small files, made from the published dataset.

They are not committed. The docs workflow makes them from the release named in docs/company/source.json and refuses a
file whose sha256 differs.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import urllib.request
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledgerflow.opendata.spec import ANNUAL_VERSIONS, COMPANIES, DATASETS

if TYPE_CHECKING:
    import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
SOURCE = ROOT / "docs" / "company" / "source.json"
CONCEPTS = ROOT / "dbt" / "seeds" / "sec_core_concepts.csv"
METRICS = ("revenue", "operating_income", "net_income", "eps_diluted", "operating_cash_flow")
ANNUAL_REPORT = r"^(10-K|20-F|40-F)"
SAME_YEAR_DAYS = 20


def download(folder: Path) -> None:
    source = json.loads(SOURCE.read_text(encoding="utf-8"))
    folder.mkdir(parents=True, exist_ok=True)
    for name, expected in source["sha256"].items():
        path = folder / name
        if not path.exists():
            url = f"https://huggingface.co/datasets/{source['dataset']}/resolve/{source['revision']}/{name}"
            with urllib.request.urlopen(url, timeout=120) as response:
                path.write_bytes(response.read())
        if hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            path.unlink()
            raise RuntimeError(f"{name} is not the file named in {SOURCE.name}")


def _concepts() -> list[dict[str, str]]:
    with CONCEPTS.open(encoding="utf-8", newline="") as handle:
        return [row for row in csv.DictReader(handle) if row["metric"] in METRICS]


def concept_order() -> dict[str, int]:
    """Position of each concept among those of its metric; the first one a company uses is shown."""
    return {row["concept"]: int(row["priority"]) for row in _concepts()}


def fiscal_years(versions: pd.DataFrame) -> pd.DataFrame:
    """Keep the years that an annual report covers, and one year end where filings name several a few days apart."""
    annual = versions.loc[versions["form"].str.match(ANNUAL_REPORT), ["cik", "period_end"]]
    ends = annual.value_counts().rename("uses").reset_index().sort_values(["cik", "period_end"])
    gap = ends.groupby("cik")["period_end"].diff().dt.days
    ends["year"] = (gap.isna() | (gap > SAME_YEAR_DAYS)).cumsum()
    best = ends.sort_values(["year", "uses", "period_end"]).drop_duplicates("year", keep="last")
    return versions.merge(best[["cik", "period_end"]], on=["cik", "period_end"])


def pack(rows: Iterable[tuple], order: dict[str, int]) -> dict[str, Any]:
    """One entry per company from rows sorted by company, figure and version.

    `filings`: [date, form, accession]. `figures`: [metric, year end, order, start, doubtful, [[value, filing], ...]].
    """
    packed: dict[str, Any] = {}
    figure_key, chain, seen = None, [], {}
    for cik, metric, end, concept, start, doubtful, value, filed, form, accession in rows:
        if cik not in packed:
            packed[cik], seen = {"filings": [], "figures": []}, {}
        company = packed[cik]
        if (cik, metric, end, concept, start) != figure_key:
            figure_key, chain = (cik, metric, end, concept, start), []
            company["figures"].append([METRICS.index(metric), end, order[concept], start, int(doubtful), chain])
        filing = (filed, form, accession)
        if filing not in seen:
            seen[filing] = len(company["filings"])
            company["filings"].append(list(filing))
        chain.append([int(value) if float(value).is_integer() else round(value, 4), seen[filing]])
    return packed


def _names(companies: pd.DataFrame) -> Iterable[tuple]:
    plain = companies[["cik", "name", "ticker"]].astype(object)
    return plain.where(plain.notna(), None).itertuples(index=False, name=None)


def build(folder: Path, out_dir: Path) -> dict[str, int]:
    import pandas as pd

    versions = pd.read_parquet(folder / ANNUAL_VERSIONS.name)
    companies = pd.read_parquet(folder / COMPANIES.name)
    order = concept_order()
    metric_of = {row["concept"]: row["metric"] for row in _concepts()}
    chosen = versions[versions["metric"].isin(METRICS) & versions["concept"].isin(order)]
    kept = fiscal_years(chosen)
    out_dir.mkdir(parents=True, exist_ok=True)
    names = {cik: (name or f"Company {cik}", ticker or "") for cik, name, ticker in _names(companies)}
    kept = kept.sort_values(["cik", "metric", "period_end", "concept", "period_start", "version_no"])
    for column in ("period_start", "period_end", "known_from"):
        kept[column] = kept[column].dt.strftime("%Y-%m-%d")
    columns = [
        "cik", "metric", "period_end", "concept", "period_start", "scale_doubtful", "value", "known_from", "form",
        "accession_number",
    ]
    packed = pack(kept[columns].itertuples(index=False, name=None), order)
    shards: dict[str, dict[str, Any]] = {}
    for cik, company in packed.items():
        shards.setdefault(cik[-2:], {})[cik] = company
    for shard, content in shards.items():
        text = json.dumps(content, separators=(",", ":"), ensure_ascii=False)
        (out_dir / f"{shard}.json").write_text(text, encoding="utf-8", newline="\n")
    # Size puts Microsoft before a small company whose name starts the same way.
    money = kept[kept["metric"].isin(["revenue", "net_income"]) & ~kept["scale_doubtful"]]
    size = money["value"].abs().groupby(money["cik"]).max()
    index = [[cik, *names[cik], round(10 * math.log10(max(size.get(cik, 1.0), 1.0)))] for cik in packed]
    index.sort(key=lambda row: row[1].upper())
    source = json.loads(SOURCE.read_text(encoding="utf-8")) if SOURCE.exists() else {}
    tags = [{str(rank): name for name, rank in order.items() if metric_of[name] == metric} for metric in METRICS]
    head = {"known_through": versions["known_from"].max().date().isoformat(), "dataset": source.get("dataset"), "tags": tags, "companies": index}
    text = json.dumps(head, separators=(",", ":"), ensure_ascii=False)
    (out_dir / "index.json").write_text(text, encoding="utf-8", newline="\n")
    return {"companies": len(index), "versions": len(kept), "left_out": len(chosen) - len(kept)}


def source_entry(manifest: dict[str, Any], revision: str) -> dict[str, Any]:
    """What docs/company/source.json holds: the release on Hugging Face and the hash of each file used."""
    wanted = (ANNUAL_VERSIONS.name, COMPANIES.name)
    hashes = {entry["name"]: entry["sha256"] for entry in manifest["files"] if entry["name"] in wanted}
    return {
        "dataset": f"senti12/{DATASETS['company-fundamentals'].slug}",
        "revision": revision,
        "sha256": hashes,
    }
