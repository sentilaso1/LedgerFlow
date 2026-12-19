"""CLI: write or check the generated artifacts (data dictionary and dbt contract macros)."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .dbt_gen import render_macros
from .dictionary import render_data_dictionary
from .registry import CONTRACTS

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PATH = ROOT / "docs" / "governance" / "DATA_DICTIONARY.md"
DEFAULT_MACRO_DIR = ROOT / "dbt" / "macros" / "generated"


def _expected_files(path: Path, macro_dir: Path) -> dict[Path, str]:
    files = {path: render_data_dictionary(CONTRACTS.values())}
    for name, contract in sorted(CONTRACTS.items()):
        files[macro_dir / f"contract_{name}.sql"] = render_macros(contract)
    return files


def check(path: Path = DEFAULT_PATH, macro_dir: Path = DEFAULT_MACRO_DIR) -> list[str]:
    """Return reasons the check fails; empty means contracts are valid and generated files are in sync."""
    reasons = [f"{name}: {p}" for name, c in sorted(CONTRACTS.items()) for p in c.validate()]
    expected = _expected_files(path, macro_dir)
    for target, text in expected.items():
        if not target.exists():
            reasons.append(f"{target} does not exist; run `python -m ledgerflow.contracts`")
        elif target.read_text(encoding="utf-8") != text:
            reasons.append(f"{target} is out of date; run `python -m ledgerflow.contracts`")
    if macro_dir.exists():
        for stale in sorted(set(macro_dir.glob("contract_*.sql")) - set(expected)):
            reasons.append(f"{stale} has no contract; delete it")
    return reasons


def write(path: Path = DEFAULT_PATH, macro_dir: Path = DEFAULT_MACRO_DIR) -> list[Path]:
    written = []
    for target, text in _expected_files(path, macro_dir).items():
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="\n") as fh:
            fh.write(text)
        written.append(target)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.contracts")
    parser.add_argument(
        "--check", action="store_true", help="fail if generated files drift or a contract is invalid"
    )
    args = parser.parse_args(argv)
    if args.check:
        reasons = check()
        for reason in reasons:
            print(reason, file=sys.stderr)
        return 1 if reasons else 0
    problems = [f"{n}: {p}" for n, c in sorted(CONTRACTS.items()) for p in c.validate()]
    if problems:
        for problem in problems:
            print(problem, file=sys.stderr)
        return 1
    for target in write():
        print(f"wrote {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
