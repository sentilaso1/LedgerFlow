"""Read the published tables at one snapshot each and write the files of a dataset."""

from __future__ import annotations

import hashlib
import json
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING, Any

from ledgerflow.opendata.spec import (
    ANNUAL_VERSIONS,
    BANK_FAILURES,
    BANK_QUARTERS,
    COMPANIES,
    FUNDAMENTALS,
    Dataset,
    File,
)

if TYPE_CHECKING:
    import pyarrow as pa

SCALE_JUMP = 500
CAPITAL_RATIOS = ("tier1_leverage_pct", "total_risk_based_capital_pct")
OUTCOMES = ("failed_within_12m", "assisted_within_12m")


def _row_filter(file: File) -> Any:
    from pyiceberg.expressions import And, GreaterThanOrEqual, LessThanOrEqual

    if file is ANNUAL_VERSIONS:
        return And(GreaterThanOrEqual("duration_days", 350), LessThanOrEqual("duration_days", 380))
    return None


def read(catalog: Any, file: File) -> tuple[pa.Table, int]:
    table = catalog.load_table(file.table)
    snapshot = table.current_snapshot().snapshot_id
    fields = tuple(dict.fromkeys(column.source for column in file.columns))
    options: dict[str, Any] = {"snapshot_id": snapshot, "selected_fields": fields}
    if (row_filter := _row_filter(file)) is not None:
        options["row_filter"] = row_filter
    return table.scan(**options).to_arrow(), snapshot


def shape(file: File, raw: pa.Table) -> pa.Table:
    """Published names and order, plain types, sorted by key; unknown outcomes are empty instead of false."""
    import pyarrow as pa
    import pyarrow.compute as pc

    arrays = {}
    for column in file.columns:
        values = raw[column.source]
        if pa.types.is_decimal(values.type):
            values = values.cast(pa.float64())
        elif pa.types.is_large_string(values.type):
            values = values.cast(pa.string())
        elif pa.types.is_date32(values.type) and file.name.endswith(".parquet"):
            values = values.cast(pa.timestamp("ms"))  # a date column would reach pandas as plain objects
        arrays[column.name] = values
    table = pa.table(arrays)

    def put(name: str, values: Any) -> None:
        nonlocal table
        table = table.set_column(table.column_names.index(name), name, values)

    if file is BANK_QUARTERS:
        empty = pa.scalar(None, pa.bool_())
        for name in OUTCOMES:
            put(name, pc.if_else(table["outcome_known"], table[name], empty))
        nothing = pa.scalar(None, table["failure_date"].type)
        put("failure_date", pc.if_else(table["outcome_known"], table["failure_date"], nothing))
        # The FDIC writes 0 for a ratio the bank did not report. A bank with equity has no capital ratio of zero.
        for name in CAPITAL_RATIOS:
            absent = pc.and_(pc.equal(table[name], 0.0), pc.greater(table["equity_to_assets_pct"], 0.0))
            put(name, pc.if_else(pc.fill_null(absent, False), pa.scalar(None, pa.float64()), table[name]))
    if file is BANK_FAILURES:
        put("acquirer", pc.if_else(pc.equal(table["acquirer"], "0"), pa.scalar(None, pa.string()), table["acquirer"]))
    if file is FUNDAMENTALS:
        # A period that ends on the day of the row was filed before it ended: the company typed a wrong date.
        claims = (pc.coalesce(table["total_liabilities"], pa.scalar(0.0)), pc.coalesce(table["total_equity"], pa.scalar(0.0)))
        both = pc.and_(pc.is_valid(table["total_liabilities"]), pc.is_valid(table["total_equity"]))
        funding = pc.if_else(both, pc.add(*claims), pa.scalar(None, pa.float64()))
        flag = table["has_implausible_value"]
        for sign in (
            pc.greater_equal(table["fy_period_end"], table["as_of_date"]),
            pc.greater_equal(table["balance_sheet_date"], table["as_of_date"]),
            pc.less(table["total_assets"], 0.0),
            pc.greater(pc.abs(table["eps_diluted_fy"]), 100_000.0),
            pc.greater(table["cash"], pc.multiply(table["total_assets"], 1.01)),
            # Small shells and blank-check companies really do look like this; no such company has 100 billion.
            pc.and_(pc.greater(table["total_assets"], 1e11), pc.greater(table["total_assets"], pc.multiply(pc.abs(funding), 10.0))),
        ):
            flag = pc.or_(flag, pc.fill_null(sign, False))
        put("has_implausible_value", flag)
    if file is ANNUAL_VERSIONS:
        put("scale_doubtful", scale_doubtful(table))
    return table.sort_by([(name, "ascending") for name in file.key])


def scale_doubtful(table: pa.Table) -> pa.Array:
    """True for every version of a figure that has two versions 500 times or more apart (zeros do not count)."""
    import numpy as np
    import pyarrow as pa

    key = [name for name in ANNUAL_VERSIONS.key if name != "version_no"]
    frame = table.select(key).to_pandas()
    frame["size"] = np.abs(table["value"].to_numpy())
    frame.loc[frame["size"] == 0, "size"] = np.nan
    sizes = frame.groupby(key, sort=False)["size"]
    return pa.array((sizes.transform("max") >= SCALE_JUMP * sizes.transform("min")).to_numpy())


def keep_companies(table: pa.Table, used: set[str]) -> pa.Table:
    """Only companies with figures. One that the SEC directory lacks keeps its number and gets no invented name."""
    import pyarrow as pa
    import pyarrow.compute as pc

    kept = table.filter(pc.is_in(table["cik"], pa.array(sorted(used), table["cik"].type)))
    missing = sorted(used - set(kept["cik"].to_pylist()))
    bare = pa.table({name: pa.array(missing if name == "cik" else [None] * len(missing), kept[name].type) for name in kept.column_names})
    return pa.concat_tables([kept, bare]).sort_by("cik")


def _write(table: pa.Table, path: Path) -> None:
    import pyarrow.csv as pacsv
    import pyarrow.parquet as pq

    if path.suffix == ".parquet":
        pq.write_table(table, path, compression="zstd", compression_level=9)
    else:
        pacsv.write_csv(table, path)


def build(dataset: Dataset, catalog: Any, out_dir: Path) -> dict[str, pa.Table]:
    import pyarrow.compute as pc

    out_dir.mkdir(parents=True, exist_ok=True)
    tables: dict[str, pa.Table] = {}
    manifest: dict[str, Any] = {"dataset": dataset.slug, "built_on": date.today().isoformat(), "files": []}
    for file in dataset.files:
        raw, snapshot = read(catalog, file)
        table = shape(file, raw)
        if file is COMPANIES:
            used = set(pc.unique(tables[FUNDAMENTALS.name]["cik"]).to_pylist())
            used |= set(pc.unique(tables[ANNUAL_VERSIONS.name]["cik"]).to_pylist())
            table = keep_companies(table, used)
        path = out_dir / file.name
        _write(table, path)
        tables[file.name] = table
        manifest["files"].append(
            {
                "name": file.name,
                "rows": table.num_rows,
                "columns": table.num_columns,
                "bytes": path.stat().st_size,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "source_snapshot": str(snapshot),
            }
        )
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8", newline="\n")
    return tables
