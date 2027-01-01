"""Name the published files that the company page and the Python package read: python -m ledgerflow.opendata pin

Run it after uploading a dataset. It asks Hugging Face for the newest version and the sha256 of each file, and takes the two files
that live in this repository from its last commit that changed them. Push that commit first.
"""

from __future__ import annotations

import csv
import hashlib
import json
import subprocess
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "packages" / "ledgerflow-data" / "ledgerflow_data"
COMPANY_SOURCE = ROOT / "docs" / "company" / "source.json"
HUB = "https://huggingface.co"
OWNER = "senti12"
REPOSITORY = "sentilaso1/LedgerFlow"
DATASETS = ("us-bank-failures-early-warning", "us-company-fundamentals-as-known")
IN_GIT = ("docs/county/source/deposits.parquet", "docs/ds/credit_union_failures.csv")


def _get(url: str) -> Any:
    with urllib.request.urlopen(url, timeout=60) as response:
        return json.load(response)


def tags() -> dict[str, list[str]]:
    """{annual figure: its tags, best first}, from the seed the warehouse uses. The versions file has no balance sheets."""
    with (ROOT / "dbt" / "seeds" / "sec_core_concepts.csv").open(encoding="utf-8", newline="") as handle:
        rows = sorted((r for r in csv.DictReader(handle) if r["period_type"] == "duration"), key=lambda r: (r["metric"], int(r["priority"])))
    out: dict[str, list[str]] = {}
    for row in rows:
        out.setdefault(row["metric"], []).append(row["concept"])
    return out


def pin() -> dict[str, dict[str, Any]]:
    files: dict[str, dict[str, Any]] = {}
    for name in DATASETS:
        revision = _get(f"{HUB}/api/datasets/{OWNER}/{name}")["sha"]
        for item in _get(f"{HUB}/api/datasets/{OWNER}/{name}/tree/{revision}"):
            if item["path"].endswith(".parquet"):
                url = f"{HUB}/datasets/{OWNER}/{name}/resolve/{revision}/{item['path']}"
                files[item["path"]] = {"url": url, "bytes": item["size"], "sha256": item["lfs"]["oid"]}
        if name == "us-company-fundamentals-as-known":
            source = json.loads(COMPANY_SOURCE.read_text(encoding="utf-8"))
            source.update(revision=revision, sha256={n: files[n]["sha256"] for n in source["sha256"]})
            COMPANY_SOURCE.write_text(json.dumps(source, indent=2) + "\n", encoding="utf-8", newline="\n")
    for path in IN_GIT:
        commit = subprocess.run(["git", "log", "-1", "--format=%H", "--", path], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
        body = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=ROOT, capture_output=True, check=True).stdout
        files[Path(path).name] = {"url": f"https://raw.githubusercontent.com/{REPOSITORY}/{commit}/{path}", "bytes": len(body), "sha256": hashlib.sha256(body).hexdigest()}
    for name, content in (("files.json", files), ("tags.json", tags())):
        (PACKAGE / name).write_text(json.dumps(content, indent=2) + "\n", encoding="utf-8", newline="\n")
    return files
