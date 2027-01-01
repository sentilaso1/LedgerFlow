"""The page of a dataset: its text from docs/open-data, its tables from the spec and the manifest."""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from ledgerflow.opendata.spec import Dataset

TEXTS = Path(__file__).resolve().parents[2] / "docs" / "open-data"
LICENSE = "CC-BY-4.0"


def body(dataset: Dataset, text: str, manifest: dict[str, Any]) -> str:
    written = {entry["name"]: entry for entry in manifest["files"]}
    lines = ["| File | Rows | Columns | Size | What it holds |", "| --- | ---: | ---: | ---: | --- |"]
    for file in dataset.files:
        entry = written[file.name]
        size = f"{entry['bytes'] / 1e6:,.1f} MB"
        lines.append(f"| `{file.name}` | {entry['rows']:,} | {entry['columns']} | {size} | {file.description} |")
    columns = []
    for file in dataset.files:
        columns += [f"### `{file.name}`", "", f"One row per {', '.join(f'`{name}`' for name in file.key)}.", ""]
        columns += ["| Column | Meaning |", "| --- | --- |"]
        columns += [f"| `{column.name}` | {column.description} |" for column in file.columns] + [""]
    for mark in ("{files}", "{columns}", "{built_on}"):
        if mark not in text:
            raise ValueError(f"the text of {dataset.slug} has no {mark}")
    text = text.replace("{files}", "\n".join(lines)).replace("{columns}", "\n".join(columns).strip())
    return text.replace("{built_on}", manifest["built_on"])


def hugging_face(dataset: Dataset, page: str) -> str:
    head = ["---", f"pretty_name: {json.dumps(dataset.title)}", "license: cc-by-4.0", "language: [en]"]
    head += ["task_categories: [tabular-classification]", "size_categories: [1M<n<10M]"]
    head += [f"tags: [{', '.join(dataset.tags)}]", "configs:"]
    for number, file in enumerate(dataset.files):
        head += [f"- config_name: {Path(file.name).stem}", f"  data_files: {file.name}"]
        head += ["  default: true"] if number == 0 else []
    return "\n".join([*head, "---", "", f"# {dataset.title}", "", page])


def kaggle(dataset: Dataset, page: str, owner: str) -> dict[str, Any]:
    if not (6 <= len(dataset.title) <= 50 and 20 <= len(dataset.subtitle) <= 80):
        raise ValueError(f"{dataset.slug}: Kaggle wants a title of 6 to 50 and a subtitle of 20 to 80 characters")
    return {
        "id": f"{owner}/{dataset.slug}",
        "title": dataset.title,
        "subtitle": dataset.subtitle,
        "description": page,
        "licenses": [{"name": LICENSE}],
        "keywords": list(dataset.tags),
        "resources": [
            {
                "path": file.name,
                "description": file.description,
                "schema": {"fields": [{"name": c.name, "description": c.description} for c in file.columns]},
            }
            for file in dataset.files
        ],
    }


def write(dataset: Dataset, name: str, folder: Path, owner: str) -> None:
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    page = body(dataset, (TEXTS / f"{name}.md").read_text(encoding="utf-8"), manifest)
    (folder / "README.md").write_text(hugging_face(dataset, page), encoding="utf-8", newline="\n")
    metadata = json.dumps(kaggle(dataset, page, owner), indent=2) + "\n"
    (folder / "dataset-metadata.json").write_text(metadata, encoding="utf-8", newline="\n")
    shutil.copyfile(TEXTS / dataset.notebook, folder / dataset.notebook)
