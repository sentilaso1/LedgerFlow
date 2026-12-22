"""CLI: python -m ledgerflow.ingest {fdic,treasury,ecb} ..."""

import argparse
import logging
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from ledgerflow.ingest import Settings, load_settings
from ledgerflow.ingest import ecb as ecb_src
from ledgerflow.ingest import fdic as fd
from ledgerflow.ingest import treasury as tr
from ledgerflow.ingest.bronze import (
    Bronze,
    connect,
    latest_ok_manifests,
    should_skip,
    should_skip_year,
    to_arrow,
    utcnow,
)
from ledgerflow.ingest.http import JsonClient
from ledgerflow.ingest.landing import (
    Landing,
    make_s3_client,
    manifest_key,
    partition_name,
    summary_key,
    year_partition_name,
)

log = logging.getLogger("ledgerflow.ingest")


@dataclass
class DatasetStats:
    expected: int = 0
    landed: int = 0
    bronze: int = 0
    pages: int = 0
    bytes: int = 0
    distinct_ids: int = 0
    skipped: int = 0
    failed: int = 0
    failures: list[str] = field(default_factory=list)


class Runner:
    def __init__(
        self,
        settings: Settings,
        run_id: str,
        client: JsonClient | None = None,
        *,
        source: str = "fdic",
        min_interval: float | None = None,
    ):
        interval = min_interval if min_interval is not None else (0.5 if source == "fdic" else 0.4)
        self.run_id = run_id
        self.source = source
        self.client = client or JsonClient(min_interval=interval)
        self.landing = Landing(make_s3_client(settings), settings.s3_bucket, source=source)
        self.bronze = Bronze(connect(settings))
        self.stats: dict[str, DatasetStats] = {}

    def _stats(self, dataset: str) -> DatasetStats:
        return self.stats.setdefault(dataset, DatasetStats())

    def _record_manifest(self, dataset: str, partition: str, **values: Any) -> None:
        row = {"run_id": self.run_id, "dataset": dataset, "partition": partition, **values}
        self.bronze.append_manifest(row)
        self.landing.put_json(manifest_key(self.run_id, dataset, partition, source=self.source), row)

    def _land(self, dataset: str, partition: str, data: fd.FetchedDataset, *, ext: str = "json") -> None:
        for page in data.pages:
            self.landing.put_page(dataset, partition, page.number, page.gz_body, ext=ext)

    def load_one(
        self,
        spec_name: str,
        name: str,
        data: fd.FetchedDataset,
        partition: str,
        started_at: datetime,
        repdte: str | None = None,
        renames: dict[str, str] | None = None,
        *,
        partition_col: str | None = None,
        partition_val: str | None = None,
        add_partition_col: bool = False,
        landing_ext: str = "json",
    ) -> None:
        """Land the pages, write bronze, verify counts, write the manifest. Raises on any mismatch."""
        if repdte is not None:
            partition_col = "repdte"
            partition_val = repdte
        stats = self._stats(spec_name)
        stats.expected += data.expected_rows
        stats.pages += len(data.pages)
        stats.bytes += data.wire_bytes
        stats.distinct_ids += data.distinct_ids
        status, bronze_rows = "failed", 0
        try:
            self._land(spec_name, partition, data, ext=landing_ext)
            stats.landed += data.landed_rows
            arrow = to_arrow(
                [(p.number, p.records) for p in data.pages],
                data.union_keys(),
                self.run_id,
                data.source_index,
                utcnow(),
                renames,
                partition=partition_val if add_partition_col else None,
            )
            if partition_col is not None and partition_val is not None:
                bronze_rows = self.bronze.replace_partition(name, arrow, partition_col, partition_val)
            else:
                bronze_rows = self.bronze.replace_all(name, arrow)
            stats.bronze += bronze_rows
            if bronze_rows != data.landed_rows:
                raise fd.SourceError(
                    f"{spec_name} {partition}: bronze {bronze_rows} != landed {data.landed_rows}"
                )
            status = "ok"
        finally:
            self._record_manifest(
                spec_name,
                partition,
                source_index=data.source_index,
                expected_rows=data.expected_rows,
                landed_rows=data.landed_rows,
                bronze_rows=bronze_rows,
                pages=len(data.pages),
                started_at=started_at,
                finished_at=utcnow(),
                status=status,
            )

    def run_agg(self, write: bool) -> list[dict[str, Any]]:
        started = utcnow()
        index, total, rows, resp = fd.fetch_agg(self.client)
        if write:
            page = fd.FetchedPage(1, resp.gz_body, rows)
            data = fd.FetchedDataset(index, len(rows), [page], resp.wire_bytes)
            # agg rows carry `count`; bronze names it row_count (sum_* keep their names)
            self.load_one(
                fd.AGG_NAME,
                "bronze.fdic_financials_agg",
                data,
                "all",
                started,
                renames={"count": "row_count"},
            )
            print(f"[financials_agg] {len(rows)} report dates, {total:,} bank-quarters, index {index}")
        for r in rows:
            r["_index"] = index
        return rows

    def run_whole(self, spec: fd.DatasetSpec) -> None:
        started = utcnow()
        t0 = time.time()
        data = fd.fetch_dataset(self.client, spec)
        self.load_one(spec.name, spec.table, data, "all", started)
        print(
            f"[{spec.name}] {data.landed_rows:,} rows, {len(data.pages)} pages, "
            f"{data.wire_bytes / 1e6:.1f} MB, {time.time() - t0:.1f}s"
        )

    def run_financials(
        self, agg_rows: list[dict[str, Any]], lo: str, hi: str, workers: int, force: bool
    ) -> None:
        spec = fd.SPECS["financials"]
        wanted = [r for r in agg_rows if lo <= r["REPDTE"] <= hi]
        if not wanted:
            raise fd.SourceError(f"no report dates between {lo} and {hi}")
        latest = latest_ok_manifests(self.bronze.manifest_rows())
        stats = self._stats("financials")

        def work(row: dict[str, Any]) -> None:
            repdte, expected = row["REPDTE"], int(row["count"])
            partition = partition_name(repdte)
            if should_skip(latest.get(("financials", partition)), row["_index"], expected, force):
                stats.skipped += 1
                print(f"[financials {repdte}] skipped (unchanged: {expected:,} rows, index {row['_index']})")
                return
            started, t0 = utcnow(), time.time()
            try:
                data = fd.fetch_dataset(self.client, spec, extra_filter=f"REPDTE:{repdte}")
                if data.expected_rows != expected:
                    raise fd.SourceError(
                        f"{repdte}: partition has {data.expected_rows} rows, aggregate says {expected}"
                    )
                self.load_one("financials", spec.table, data, partition, started, repdte=repdte)
                print(
                    f"[financials {repdte}] {data.landed_rows:,} rows, {len(data.pages)} pages, "
                    f"{data.wire_bytes / 1e6:.1f} MB, {time.time() - t0:.1f}s"
                )
            except Exception as exc:  # keep other partitions going; reported at the end
                stats.failed += 1
                stats.failures.append(f"{repdte}: {exc}")
                print(f"[financials {repdte}] FAILED: {exc}", file=sys.stderr)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(work, wanted))

    def run_treasury_dataset(
        self,
        spec: tr.TreasurySpec,
        year_from: int,
        year_to: int,
        *,
        current_year: int,
        force: bool,
    ) -> None:
        years = tr.years_for_spec(spec, year_from, year_to)
        stats = self._stats(spec.name)
        if not years:
            print(f"[{spec.name}] no partitions in {year_from}..{year_to} (starts {spec.first_year})")
            return
        latest = latest_ok_manifests(self.bronze.manifest_rows())
        for year in years:
            partition = year_partition_name(year)
            prev = latest.get((spec.name, partition))
            started, t0 = utcnow(), time.time()
            try:
                if spec.kind == "fiscal":
                    if not force and year < current_year and prev is not None:
                        probe_idx, probe_expected = tr.probe_fiscal_year(self.client, spec, year)
                        if should_skip_year(
                            prev,
                            probe_idx,
                            probe_expected,
                            year=year,
                            current_year=current_year,
                            force=force,
                        ):
                            stats.skipped += 1
                            print(f"[{spec.name} {year}] skipped (unchanged: {probe_expected:,} rows)")
                            continue
                    data = tr.fetch_fiscal_year(self.client, spec, year)
                else:
                    data = tr.fetch_yield_curve_year(self.client, year)
                    if should_skip_year(
                        prev,
                        data.source_index,
                        data.expected_rows,
                        year=year,
                        current_year=current_year,
                        force=force,
                    ):
                        stats.skipped += 1
                        print(f"[{spec.name} {year}] skipped (unchanged: {data.expected_rows:,} rows)")
                        continue
                self.load_one(
                    spec.name,
                    spec.table,
                    data,
                    partition,
                    started,
                    partition_col="_partition",
                    partition_val=partition,
                    add_partition_col=True,
                    landing_ext=spec.ext,
                )
                print(
                    f"[{spec.name} {year}] {data.landed_rows:,} rows, {len(data.pages)} pages, "
                    f"{data.wire_bytes / 1e6:.2f} MB, {time.time() - t0:.1f}s"
                )
            except Exception as exc:  # keep other partitions going; reported at the end
                stats.failed += 1
                stats.failures.append(f"{year}: {exc}")
                print(f"[{spec.name} {year}] FAILED: {exc}", file=sys.stderr)

    def run_ecb(self, *, force: bool) -> None:
        stats = self._stats(ecb_src.DATASET_NAME)
        latest = latest_ok_manifests(self.bronze.manifest_rows())
        prev = latest.get((ecb_src.DATASET_NAME, "all"))
        started, t0 = utcnow(), time.time()
        data = ecb_src.fetch_fx_daily(self.client)
        if should_skip(prev, data.source_index, data.expected_rows, force=force):
            stats.skipped += 1
            print(
                f"[{ecb_src.DATASET_NAME}] skipped (unchanged: {data.expected_rows:,} rows, "
                f"{data.source_index})"
            )
            return
        self.load_one(
            ecb_src.DATASET_NAME,
            ecb_src.TABLE_NAME,
            data,
            "all",
            started,
            landing_ext="csv",
        )
        print(
            f"[{ecb_src.DATASET_NAME}] {data.landed_rows:,} rows, {len(data.pages)} pages, "
            f"{data.wire_bytes / 1e6:.2f} MB, {time.time() - t0:.1f}s"
        )


def summarize(stats: dict[str, DatasetStats], wall: float) -> dict[str, Any]:
    return {"wall_seconds": round(wall, 1), "datasets": {k: vars(v) for k, v in stats.items()}}


def _finish_run(runner: Runner, run_id: str, t0: float, exit_code: int) -> int:
    if any(s.failed for s in runner.stats.values()):
        exit_code = 1
    summary = summarize(runner.stats, time.time() - t0)
    runner.landing.put_json(summary_key(run_id, source=runner.source), {"run_id": run_id, **summary})
    width = max(16, max((len(k) for k in runner.stats), default=14) + 2)
    print(f"\nrun {run_id} finished in {summary['wall_seconds']}s (exit {exit_code})")
    print(
        f"{'dataset':<{width}}{'expected':>12}{'landed':>12}{'bronze':>12}{'distinct':>12}"
        f"{'pages':>7}{'MB':>9}{'skipped':>9}{'failed':>8}"
    )
    for name, s in runner.stats.items():
        print(
            f"{name:<{width}}{s.expected:>12,}{s.landed:>12,}{s.bronze:>12,}{s.distinct_ids:>12,}"
            f"{s.pages:>7}{s.bytes / 1e6:>9.1f}{s.skipped:>9}{s.failed:>8}"
        )
    return exit_code


def run(args: argparse.Namespace) -> int:
    datasets = [d.strip() for d in args.datasets.split(",") if d.strip()]
    unknown = set(datasets) - set(fd.ALL_DATASETS)
    if not datasets or unknown:
        print(f"unknown datasets: {sorted(unknown)}", file=sys.stderr)
        return 2
    run_id = args.run_id or utcnow().strftime("%Y%m%dT%H%M%SZ")
    runner = Runner(load_settings(), run_id, source="fdic")
    t0 = time.time()
    exit_code = 0
    agg_rows: list[dict[str, Any]] = []
    try:
        if "financials_agg" in datasets or "financials" in datasets:
            agg_rows = runner.run_agg(write="financials_agg" in datasets)
        for name in ("institutions", "history", "failures"):
            if name in datasets:
                runner.run_whole(fd.SPECS[name])
        if "financials" in datasets:
            runner.run_financials(agg_rows, args.repdte_from, args.repdte_to, args.workers, args.force)
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        exit_code = 1
    return _finish_run(runner, run_id, t0, exit_code)


def run_treasury(args: argparse.Namespace) -> int:
    datasets = [d.strip() for d in args.datasets.split(",") if d.strip()]
    unknown = set(datasets) - set(tr.ALL_DATASETS)
    if not datasets or unknown:
        print(f"unknown datasets: {sorted(unknown)}", file=sys.stderr)
        return 2
    current_year = utcnow().year
    year_to = args.year_to if args.year_to is not None else current_year
    if args.year_from > year_to:
        print(f"--year-from ({args.year_from}) must be <= --year-to ({year_to})", file=sys.stderr)
        return 2
    run_id = args.run_id or utcnow().strftime("%Y%m%dT%H%M%SZ")
    runner = Runner(load_settings(), run_id, source="treasury")
    t0 = time.time()
    exit_code = 0
    try:
        for name in tr.ALL_DATASETS:
            if name in datasets:
                runner.run_treasury_dataset(
                    tr.SPECS[name],
                    args.year_from,
                    year_to,
                    current_year=current_year,
                    force=args.force,
                )
    except Exception as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        exit_code = 1
    return _finish_run(runner, run_id, t0, exit_code)


def run_ecb(args: argparse.Namespace) -> int:
    run_id = args.run_id or utcnow().strftime("%Y%m%dT%H%M%SZ")
    runner = Runner(load_settings(), run_id, source="ecb")
    t0 = time.time()
    exit_code = 0
    try:
        runner.run_ecb(force=args.force)
    except Exception as exc:
        stats = runner._stats(ecb_src.DATASET_NAME)
        stats.failed += 1
        stats.failures.append(str(exc))
        print(f"FAILED: {exc}", file=sys.stderr)
        exit_code = 1
    return _finish_run(runner, run_id, t0, exit_code)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.ingest")
    sub = parser.add_subparsers(dest="source", required=True)

    p = sub.add_parser("fdic", help="ingest FDIC BankFind datasets")
    p.add_argument("--datasets", default=",".join(fd.ALL_DATASETS))
    p.add_argument("--repdte-from", default="19840331")
    p.add_argument("--repdte-to", default="99991231", help="default: latest report date FDIC publishes")
    p.add_argument("--workers", type=int, default=4)
    p.add_argument("--force", action="store_true", help="reload partitions even if unchanged")
    p.add_argument("--run-id", default=None)

    pt = sub.add_parser("treasury", help="ingest US Treasury Fiscal Data and par yield curve datasets")
    pt.add_argument("--datasets", default=",".join(tr.ALL_DATASETS))
    pt.add_argument("--year-from", type=int, default=1990)
    pt.add_argument("--year-to", type=int, default=None, help="default: current calendar year")
    pt.add_argument("--force", action="store_true", help="reload partitions even if unchanged")
    pt.add_argument("--run-id", default=None)

    pe = sub.add_parser("ecb", help="ingest ECB daily euro reference exchange rates")
    pe.add_argument("--force", action="store_true", help="reload even if unchanged")
    pe.add_argument("--run-id", default=None)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.source == "treasury":
        return run_treasury(args)
    if args.source == "ecb":
        return run_ecb(args)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
