"""CLI: python -m ledgerflow.ingest {fdic,treasury,ecb,sec} ..."""

import argparse
import hashlib
import logging
import sys
import time
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from ledgerflow.ingest import Settings, load_settings
from ledgerflow.ingest import ecb as ecb_src
from ledgerflow.ingest import fdic as fd
from ledgerflow.ingest import sec as sec_src
from ledgerflow.ingest import treasury as tr
from ledgerflow.ingest.bronze import (
    Bronze,
    columns_to_arrow,
    connect,
    latest_ok_manifests,
    should_skip,
    should_skip_snapshot,
    should_skip_year,
    to_arrow,
    utcnow,
)
from ledgerflow.ingest.http import JsonClient
from ledgerflow.ingest.landing import (
    Landing,
    cik_bucket_partition_name,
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
        landing: Landing | None = None,
        bronze: Any = None,
    ):
        interval = min_interval if min_interval is not None else (0.5 if source == "fdic" else 0.4)
        self.run_id = run_id
        self.source = source
        self.client = client or JsonClient(min_interval=interval)
        self.landing = landing or Landing(make_s3_client(settings), settings.s3_bucket, source=source)
        self.bronze = bronze if bronze is not None else Bronze(connect(settings))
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

    def run_partitioned(
        self,
        dataset: str,
        agg_rows: list[dict[str, Any]],
        lo: str,
        hi: str,
        workers: int,
        force: bool,
    ) -> None:
        spec = fd.SPECS[dataset]
        in_range = [r for r in agg_rows if lo <= r["REPDTE"] <= hi]
        if not in_range:
            raise fd.SourceError(f"no report dates between {lo} and {hi}")
        wanted = (
            [r for r in in_range if r["REPDTE"] >= fd.SECURITIES_FIRST_REPDTE]
            if dataset == "securities"
            else in_range
        )
        stats = self._stats(dataset)
        if not wanted:
            print(f"[{dataset}] no partitions in {lo}..{hi} (starts {fd.SECURITIES_FIRST_REPDTE})")
            return
        latest = latest_ok_manifests(self.bronze.manifest_rows())

        def work(row: dict[str, Any]) -> None:
            repdte, expected = row["REPDTE"], int(row["count"])
            partition = partition_name(repdte)
            if should_skip(latest.get((dataset, partition)), row["_index"], expected, force):
                stats.skipped += 1
                print(
                    f"[{dataset} {repdte}] skipped "
                    f"(unchanged: {expected:,} rows, index {row['_index']})"
                )
                return
            started, t0 = utcnow(), time.time()
            try:
                data = fd.fetch_dataset(self.client, spec, extra_filter=f"REPDTE:{repdte}")
                if data.expected_rows != expected:
                    raise fd.SourceError(
                        f"{repdte}: partition has {data.expected_rows} rows, aggregate says {expected}"
                    )
                self.load_one(dataset, spec.table, data, partition, started, repdte=repdte)
                print(
                    f"[{dataset} {repdte}] {data.landed_rows:,} rows, {len(data.pages)} pages, "
                    f"{data.wire_bytes / 1e6:.1f} MB, {time.time() - t0:.1f}s"
                )
            except Exception as exc:  # keep other partitions going; reported at the end
                stats.failed += 1
                stats.failures.append(f"{repdte}: {exc}")
                print(f"[{dataset} {repdte}] FAILED: {exc}", file=sys.stderr)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(work, wanted))

    def run_financials(
        self, agg_rows: list[dict[str, Any]], lo: str, hi: str, workers: int, force: bool
    ) -> None:
        self.run_partitioned("financials", agg_rows, lo, hi, workers, force)

    def run_branches(
        self, year_from: int, year_to: int, workers: int = 4, force: bool = False
    ) -> None:
        if year_from > year_to:
            raise fd.SourceError(f"invalid year range: {year_from}..{year_to}")
        spec = fd.SPECS["branches"]
        years = list(range(year_from, year_to + 1))
        stats = self._stats(spec.name)
        latest = latest_ok_manifests(self.bronze.manifest_rows())

        def work(year: int) -> None:
            partition = f"year={year}"
            extra_filter = f"YEAR:{year}"
            started, t0 = utcnow(), time.time()
            try:
                source_index, expected = fd.fetch_count(self.client, spec, extra_filter)
                if expected == 0:
                    if year == year_to:
                        stats.skipped += 1
                        print(f"[{spec.name} {year}] skipped (0 rows, not published yet)")
                        return
                    raise fd.SourceError(f"{spec.name} {extra_filter}: source reports 0 rows")
                if should_skip(latest.get((spec.name, partition)), source_index, expected, force):
                    stats.skipped += 1
                    print(
                        f"[{spec.name} {year}] skipped "
                        f"(unchanged: {expected:,} rows, index {source_index})"
                    )
                    return
                data = fd.fetch_dataset(self.client, spec, extra_filter=extra_filter)
                wrong = sum(str(rec.get("YEAR")) != str(year) for page in data.pages for rec in page.records)
                if wrong:
                    raise fd.SourceError(f"{spec.name} {extra_filter}: {wrong} rows carry another year")
                self.load_one(
                    spec.name,
                    spec.table,
                    data,
                    partition,
                    started,
                    partition_col="year",
                    partition_val=str(year),
                )
                print(
                    f"[{spec.name} {year}] {data.landed_rows:,} rows, {len(data.pages)} pages, "
                    f"{data.wire_bytes / 1e6:.1f} MB, {time.time() - t0:.1f}s"
                )
            except Exception as exc:  # keep other partitions going; reported at the end
                stats.failed += 1
                stats.failures.append(f"{year}: {exc}")
                print(f"[{spec.name} {year}] FAILED: {exc}", file=sys.stderr)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            list(pool.map(work, years))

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
    unknown = set(datasets) - set(fd.ALL_DATASETS) - set(fd.OPTIONAL_DATASETS)
    if not datasets or unknown:
        print(f"unknown datasets: {sorted(unknown)}", file=sys.stderr)
        return 2
    year_to = utcnow().year
    if "branches" in datasets:
        year_to = args.year_to if args.year_to is not None else year_to
        if args.year_from > year_to:
            print(f"--year-from ({args.year_from}) must be <= --year-to ({year_to})", file=sys.stderr)
            return 2
    run_id = args.run_id or utcnow().strftime("%Y%m%dT%H%M%SZ")
    runner = Runner(load_settings(), run_id, source="fdic")
    t0 = time.time()
    exit_code = 0
    agg_rows: list[dict[str, Any]] = []
    try:
        if {"financials_agg", "financials", "securities"} & set(datasets):
            agg_rows = runner.run_agg(write="financials_agg" in datasets)
        for name in ("institutions", "history", "failures"):
            if name in datasets:
                runner.run_whole(fd.SPECS[name])
        for name in ("financials", "securities"):
            if name in datasets:
                runner.run_partitioned(
                    name, agg_rows, args.repdte_from, args.repdte_to, args.workers, args.force
                )
        if "branches" in datasets:
            runner.run_branches(args.year_from, year_to, args.workers, args.force)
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


@dataclass
class SecDatasetStats:
    source_index: str = ""
    archive_companies: int = 0
    companies: int = 0
    empty_companies: int = 0
    paging_members_skipped: int = 0
    expected: int = 0
    landed: int = 0
    bronze: int = 0
    facts_by_taxonomy: dict[str, int] = field(default_factory=dict)
    buckets_ok: int = 0
    buckets_skipped: int = 0
    buckets_failed: int = 0
    bytes: int = 0
    zip_bytes: int = 0
    download_skipped: bool = False
    failures: list[str] = field(default_factory=list)


class SecRunner:
    def __init__(
        self,
        settings: Settings,
        run_id: str,
        *,
        user_agent: str,
        landing: Landing | None = None,
        bronze: Any = None,
        landing_dir: Path | None = None,
        opener: Any = None,
        sleep: Any = time.sleep,
    ):
        self.run_id = run_id
        self.source = "sec"
        self._user_agent = user_agent
        self.landing_dir = landing_dir if landing_dir is not None else settings.sec_landing_dir
        self._opener = opener
        self._sleep = sleep
        self.landing = landing or Landing(make_s3_client(settings), settings.s3_bucket, source="sec")
        self.bronze = bronze if bronze is not None else Bronze(connect(settings))
        self.stats: dict[str, SecDatasetStats] = {}

    def _stats(self, dataset: str) -> SecDatasetStats:
        return self.stats.setdefault(dataset, SecDatasetStats())

    def _record_manifest(self, dataset: str, partition: str, **values: Any) -> None:
        row = {"run_id": self.run_id, "dataset": dataset, "partition": partition, **values}
        self.bronze.append_manifest(row)
        self.landing.put_json(manifest_key(self.run_id, dataset, partition, source="sec"), row)

    def run_companyfacts(self, buckets: list[str], *, force: bool) -> None:
        stats = self._stats(sec_src.COMPANYFACTS_DATASET)
        archive = sec_src.download_sec_zip(
            sec_src.COMPANYFACTS_DATASET,
            user_agent=self._user_agent,
            landing_dir=self.landing_dir,
            opener=self._opener,
            sleep=self._sleep,
        )
        stats.source_index = archive.source_index
        stats.bytes += archive.wire_bytes
        stats.zip_bytes = archive.size_bytes
        stats.download_skipped = archive.skipped

        latest = latest_ok_manifests(self.bronze.manifest_rows())
        with zipfile.ZipFile(archive.path) as zf:
            by_bucket, total_companies = sec_src.index_companyfacts_zip(zf)
            stats.archive_companies = total_companies
            for bucket in buckets:
                partition = cik_bucket_partition_name(bucket)
                prev = latest.get((sec_src.COMPANYFACTS_DATASET, partition))
                if should_skip_snapshot(prev, archive.source_index, force=force):
                    stats.buckets_skipped += 1
                    prev_rows = prev["expected_rows"] if prev else 0
                    print(
                        f"[companyfacts {partition}] skipped "
                        f"(unchanged: {prev_rows:,} facts, {archive.source_index})"
                    )
                    continue
                started, t0 = utcnow(), time.time()
                members = by_bucket[bucket]
                status, expected_rows, bronze_rows = "failed", 0, 0
                try:
                    bf = sec_src.parse_companyfacts_bucket(zf, members, bucket=bucket)
                    expected_rows = bf.fact_count
                    arrow = columns_to_arrow(
                        bf.columns,
                        bf.pages,
                        bf.rows_in_page,
                        self.run_id,
                        archive.source_index,
                        utcnow(),
                        partition=partition,
                    )
                    # Arrow holds its own copy: free the Python lists before the write needs memory.
                    bf.columns.clear()
                    bf.pool.clear()
                    bronze_rows = self.bronze.replace_partition(
                        sec_src.COMPANYFACTS_TABLE, arrow, "_partition", partition
                    )
                    if bronze_rows != expected_rows:
                        raise fd.SourceError(
                            f"companyfacts {partition}: bronze {bronze_rows} != parsed {expected_rows}"
                        )
                    status = "ok"
                    stats.buckets_ok += 1
                    stats.companies += bf.companies
                    stats.empty_companies += bf.empty_companies
                    stats.expected += expected_rows
                    stats.landed += expected_rows
                    stats.bronze += bronze_rows
                    for tax, cnt in bf.facts_by_taxonomy.items():
                        stats.facts_by_taxonomy[tax] = stats.facts_by_taxonomy.get(tax, 0) + cnt
                    print(
                        f"[companyfacts {partition}] {bf.companies:,} companies "
                        f"({bf.empty_companies:,} empty), {bronze_rows:,} facts, "
                        f"{time.time() - t0:.1f}s"
                    )
                except Exception as exc:  # keep other buckets going; reported at the end
                    stats.buckets_failed += 1
                    stats.failures.append(f"{partition}: {exc}")
                    print(f"[companyfacts {partition}] FAILED: {exc}", file=sys.stderr)
                finally:
                    self._record_manifest(
                        sec_src.COMPANYFACTS_DATASET,
                        partition,
                        source_index=archive.source_index,
                        expected_rows=expected_rows,
                        landed_rows=expected_rows,
                        bronze_rows=bronze_rows,
                        pages=len(members),
                        started_at=started,
                        finished_at=utcnow(),
                        status=status,
                    )

    def run_submissions(self, *, force: bool) -> None:
        stats = self._stats(sec_src.SUBMISSIONS_DATASET)
        archive = sec_src.download_sec_zip(
            sec_src.SUBMISSIONS_DATASET,
            user_agent=self._user_agent,
            landing_dir=self.landing_dir,
            opener=self._opener,
            sleep=self._sleep,
        )
        stats.source_index = archive.source_index
        stats.bytes += archive.wire_bytes
        stats.zip_bytes = archive.size_bytes
        stats.download_skipped = archive.skipped

        latest = latest_ok_manifests(self.bronze.manifest_rows())
        prev = latest.get((sec_src.SUBMISSIONS_DATASET, "all"))
        if should_skip_snapshot(prev, archive.source_index, force=force):
            stats.buckets_skipped += 1
            prev_rows = prev["expected_rows"] if prev else 0
            print(f"[submissions] skipped (unchanged: {prev_rows:,} rows, {archive.source_index})")
            return

        started, t0 = utcnow(), time.time()
        status, expected_rows, bronze_rows = "failed", 0, 0
        try:
            sub = sec_src.parse_submissions_zip(archive.path)
            expected_rows = sub.companies
            stats.archive_companies = sub.companies
            stats.paging_members_skipped = sub.paging_members_skipped
            arrow = columns_to_arrow(
                sub.columns,
                sub.pages,
                sub.rows_in_page,
                self.run_id,
                archive.source_index,
                utcnow(),
            )
            bronze_rows = self.bronze.replace_all(sec_src.SUBMISSIONS_TABLE, arrow)
            if bronze_rows != expected_rows:
                raise fd.SourceError(
                    f"submissions all: bronze {bronze_rows} != parsed {expected_rows}"
                )
            status = "ok"
            stats.buckets_ok += 1
            stats.companies = sub.companies
            stats.expected = expected_rows
            stats.landed = expected_rows
            stats.bronze = bronze_rows
            print(
                f"[submissions] {bronze_rows:,} companies "
                f"({sub.paging_members_skipped:,} paging skipped), {time.time() - t0:.1f}s"
            )
        finally:
            self._record_manifest(
                sec_src.SUBMISSIONS_DATASET,
                "all",
                source_index=archive.source_index,
                expected_rows=expected_rows,
                landed_rows=expected_rows,
                bronze_rows=bronze_rows,
                pages=expected_rows,
                started_at=started,
                finished_at=utcnow(),
                status=status,
            )

    def run_nonreliance(self, *, force: bool) -> None:
        """Load the withdrawal notices from the submissions archive that is already on disk."""
        stats = self._stats(sec_src.NONRELIANCE_DATASET)
        path = sec_src.newest_local_archive(self.landing_dir)
        with path.open("rb") as f:
            digest = hashlib.file_digest(f, "sha256").hexdigest()
        source_index = sec_src.sec_source_index(sec_src.NONRELIANCE_DATASET, path.parent.name, digest)
        stats.source_index = source_index
        prev = latest_ok_manifests(self.bronze.manifest_rows()).get((sec_src.NONRELIANCE_DATASET, "all"))
        if should_skip_snapshot(prev, source_index, force=force):
            stats.buckets_skipped += 1
            print(f"[nonreliance] skipped (unchanged: {source_index})")
            return

        started, t0 = utcnow(), time.time()
        status, expected_rows, bronze_rows = "failed", 0, 0
        try:
            data = sec_src.parse_nonreliance_zip(path)
            expected_rows = data.notices
            arrow = columns_to_arrow(data.columns, data.pages, data.rows_in_page, self.run_id, source_index, utcnow())
            bronze_rows = self.bronze.replace_all(sec_src.NONRELIANCE_TABLE, arrow)
            if bronze_rows != expected_rows:
                raise fd.SourceError(f"nonreliance all: bronze {bronze_rows} != parsed {expected_rows}")
            status = "ok"
            stats.buckets_ok += 1
            stats.companies = len(set(data.columns["cik"]))
            stats.expected = stats.landed = expected_rows
            stats.bronze = bronze_rows
            print(f"[nonreliance] {bronze_rows:,} notices from {data.members:,} files, {time.time() - t0:.1f}s")
        finally:
            self._record_manifest(
                sec_src.NONRELIANCE_DATASET,
                "all",
                source_index=source_index,
                expected_rows=expected_rows,
                landed_rows=expected_rows,
                bronze_rows=bronze_rows,
                pages=expected_rows,
                started_at=started,
                finished_at=utcnow(),
                status=status,
            )


def summarize_sec(stats: dict[str, SecDatasetStats], wall: float) -> dict[str, Any]:
    datasets_doc: dict[str, Any] = {}
    total_wire = 0
    total_zip = 0
    for name, s in stats.items():
        total_wire += s.bytes
        total_zip += s.zip_bytes
        entry = dict(vars(s))
        entry["facts_by_taxonomy"] = dict(sorted(s.facts_by_taxonomy.items()))
        datasets_doc[name] = entry
    return {
        "wall_seconds": round(wall, 1),
        "bytes": total_wire,
        "zip_bytes": total_zip,
        "datasets": datasets_doc,
    }


def _finish_sec_run(runner: SecRunner, run_id: str, t0: float, exit_code: int) -> int:
    if any(s.buckets_failed for s in runner.stats.values()):
        exit_code = 1
    summary = summarize_sec(runner.stats, time.time() - t0)
    runner.landing.put_json(summary_key(run_id, source="sec"), {"run_id": run_id, **summary})
    width = max(16, max((len(k) for k in runner.stats), default=14) + 2)
    print(f"\nrun {run_id} finished in {summary['wall_seconds']}s (exit {exit_code})")
    print(
        f"{'dataset':<{width}}{'companies':>11}{'empty':>8}{'bronze':>13}"
        f"{'ok':>6}{'skipped':>9}{'failed':>8}{'wire_MB':>10}{'zip_MB':>10}"
    )
    for name, s in runner.stats.items():
        print(
            f"{name:<{width}}{s.companies:>11,}{s.empty_companies:>8,}{s.bronze:>13,}"
            f"{s.buckets_ok:>6}{s.buckets_skipped:>9}{s.buckets_failed:>8}"
            f"{s.bytes / 1e6:>10.1f}{s.zip_bytes / 1e6:>10.1f}"
        )
        if s.facts_by_taxonomy:
            parts = ", ".join(
                f"{tax}={cnt:,}" for tax, cnt in sorted(s.facts_by_taxonomy.items())
            )
            print(f"  {name} facts by taxonomy: {parts}")
        if s.paging_members_skipped:
            print(f"  {name} paging members skipped: {s.paging_members_skipped:,}")
    return exit_code


def run_sec(args: argparse.Namespace) -> int:
    datasets = [d.strip() for d in args.datasets.split(",") if d.strip()]
    unknown = set(datasets) - set(sec_src.ALL_DATASETS)
    if not datasets or unknown:
        print(f"unknown datasets: {sorted(unknown)}", file=sys.stderr)
        return 2
    try:
        buckets = sec_src.parse_buckets(args.buckets)
    except ValueError as exc:
        print(f"invalid --buckets: {exc}", file=sys.stderr)
        return 2
    settings = load_settings()
    try:
        user_agent = sec_src.sec_user_agent(settings)
    except fd.SourceError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 1
    run_id = args.run_id or utcnow().strftime("%Y%m%dT%H%M%SZ")
    runner = SecRunner(settings, run_id, user_agent=user_agent)
    t0 = time.time()
    exit_code = 0
    for name in sec_src.ALL_DATASETS:
        if name not in datasets:
            continue
        try:
            if name == sec_src.COMPANYFACTS_DATASET:
                runner.run_companyfacts(buckets, force=args.force)
            elif name == sec_src.SUBMISSIONS_DATASET:
                runner.run_submissions(force=args.force)
            else:
                runner.run_nonreliance(force=args.force)
        except Exception as exc:
            stats = runner._stats(name)
            stats.buckets_failed += 1
            stats.failures.append(str(exc))
            print(f"[{name}] FAILED: {exc}", file=sys.stderr)
            exit_code = 1
    return _finish_sec_run(runner, run_id, t0, exit_code)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m ledgerflow.ingest")
    sub = parser.add_subparsers(dest="source", required=True)

    p = sub.add_parser("fdic", help="ingest FDIC BankFind datasets")
    p.add_argument("--datasets", default=",".join(fd.ALL_DATASETS))
    p.add_argument("--repdte-from", default="19840331")
    p.add_argument("--repdte-to", default="99991231", help="default: latest report date FDIC publishes")
    p.add_argument("--year-from", type=int, default=fd.BRANCHES_FIRST_YEAR)
    p.add_argument("--year-to", type=int, default=utcnow().year, help="default: current UTC year")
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

    ps = sub.add_parser("sec", help="ingest SEC EDGAR bulk companyfacts and submissions")
    ps.add_argument("--datasets", default=",".join(sec_src.ALL_DATASETS))
    ps.add_argument("--buckets", default="00-99", help="CIK bucket range or comma list (default: 00-99)")
    ps.add_argument("--force", action="store_true", help="reload partitions even if unchanged")
    ps.add_argument("--run-id", default=None)

    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if args.source == "treasury":
        return run_treasury(args)
    if args.source == "ecb":
        return run_ecb(args)
    if args.source == "sec":
        return run_sec(args)
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
