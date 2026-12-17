# CLAUDE.md

Engineering guide for LedgerFlow. Read [PLAN.md](PLAN.md) for scope and phases.

## Layout

- `ledgerflow/` Python package; `ledgerflow/contracts/` is the declarative data contract framework (stdlib only).
- `tests/` pytest unit tests.
- `docs/governance/DATA_DICTIONARY.md` generated from contracts; never edit by hand.
- `docs/adr/` architecture decision records.
- `scripts/`, `dbt/`, `infra/`, `.github/` ingestion, models, compose and CI.

## Checks

```bash
make lint                                  # ruff
make test                                  # pytest
python -m ledgerflow.contracts --check     # contracts valid and dictionary in sync
python -m ledgerflow.contracts             # regenerate the dictionary
```

## Rules

- Money is never floating point: use `decimal(p,s)` or `bigint` with a stated unit.
- Every gold table documents its consumer: who uses it, for what, and how fresh it must be.
- Data science features are point-in-time correct: nothing published after `as_of_date`.
- Never fabricate numbers in docs; only record measured results.
- Real public data only; no synthetic data.
- Invalid rows go to quarantine with a reason; never drop them silently.
