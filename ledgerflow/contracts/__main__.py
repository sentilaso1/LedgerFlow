"""CLI: write or check docs/governance/DATA_DICTIONARY.md."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from .dictionary import render_data_dictionary
from .registry import CONTRACTS

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "docs" / "governance" / "DATA_DICTIONARY.md"


def check(path: Path = DEFAULT_PATH) -> list[str]:
    """Return reasons the check fails; empty means the dictionary is in sync and valid."""
    reasons = [f"{name}: {p}" for name, c in sorted(CONTRACTS.items()) for p in c.validate()]
    expected = render_data_dictionary(CONTRACTS.values())
    if not path.exists():
        reasons.append(f"{path} does not exist; run `python -m ledgerflow.contracts`")
    elif path.read_text(encoding="utf-8") != expected:
        reasons.append(f"{path} is out of date; run `python -m ledgerflow.contracts`")
    return reasons


def write(path: Path = DEFAULT_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as fh:
        fh.write(render_data_dictionary(CONTRACTS.values()))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.contracts")
    parser.add_argument("--check", action="store_true", help="fail if the dictionary drifts or a contract is invalid")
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
    write()
    print(f"wrote {DEFAULT_PATH}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
