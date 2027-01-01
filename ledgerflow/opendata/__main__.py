"""`python -m ledgerflow.opendata build [dataset]`: write the files, check them as a reader would,
then write what Kaggle and Hugging Face need beside them."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ledgerflow.opendata.spec import DATASETS


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.opendata")
    parser.add_argument("command", choices=("build", "check", "lookup", "pin"))
    parser.add_argument("dataset", nargs="?", choices=tuple(DATASETS), help="default: all")
    parser.add_argument("--out-dir", type=Path, default=Path("data/open"))
    parser.add_argument("--owner", default="OWNER", help="Kaggle user name, for dataset-metadata.json")
    parser.add_argument("--source-dir", type=Path, default=Path("data/open/published"), help="lookup: downloaded files")
    parser.add_argument("--lookup-dir", type=Path, default=Path("docs/company/data"), help="lookup: files of the page")
    args = parser.parse_args(argv)
    if args.command == "pin":
        from ledgerflow.opendata import pin

        for file, entry in pin.pin().items():
            print(f"[opendata] {file}: {entry['bytes'] / 1e6:.1f} MB, {entry['url']}")
        return 0
    if args.command == "lookup":
        from ledgerflow.opendata import lookup

        lookup.download(args.source_dir)
        done = lookup.build(args.source_dir, args.lookup_dir)
        print(f"[opendata] lookup page: {done['companies']:,} companies, {done['versions']:,} versions, {done['left_out']:,} left out")
        return 0

    from ledgerflow.opendata import build, cards, check

    failed = False
    for name in [args.dataset] if args.dataset else list(DATASETS):
        dataset, folder = DATASETS[name], args.out_dir / name
        if args.command == "build":
            from ledgerflow.ingest import load_settings
            from ledgerflow.ingest.bronze import connect

            for file, table in build.build(dataset, connect(load_settings()), folder).items():
                size = (folder / file).stat().st_size / 1e6
                print(f"[opendata] {name}/{file}: {table.num_rows:,} rows, {table.num_columns} columns, {size:.1f} MB")
        problems = check.check(folder, dataset)
        for problem in problems:
            print(f"[opendata] FAILED {name}: {problem}")
        failed = failed or bool(problems)
        if not problems:
            cards.write(dataset, name, folder, args.owner)
            print(f"[opendata] {name}: all checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
