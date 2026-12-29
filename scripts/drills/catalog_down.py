"""Failure drill: stop `iceberg-rest` catalog, verify partial exporter degradation, and restore."""

from __future__ import annotations

import sys
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

from ledgerflow.metrics.collect import (
    LedgerFlowMetricsCollector,
    OpsMetricsSource,
    PostgresOpsMetricsSource,
    render_metrics_text,
)
from ledgerflow.metrics.stream import StreamMetricsProber
from ledgerflow.ops.domains import SCHEMA_BRONZE
from ledgerflow.ops.store import OpsStore, PostgresOpsStore
from ledgerflow.ops.warehouse import TrinoWarehouse, Warehouse

try:
    from scripts.drills import common
except ModuleNotFoundError:  # pragma: no cover - direct script invocation fallback
    import common  # type: ignore[no-redef]

CATALOG_SERVICE = "iceberg-rest"
CORE_PROFILES: tuple[str, ...] = ("core",)

SPEC = common.DrillSpec(
    name="catalog_down",
    what_it_breaks=(
        "Stops the `iceberg-rest` catalog container (`docker compose stop iceberg-rest`), "
        "breaking Iceberg table metadata lookups through Trino while Postgres `ops` stays online."
    ),
    expected_detection=(
        "Iceberg catalog queries through Trino fail, and `LedgerFlowMetricsCollector` sets "
        "`ledgerflow_exporter_up{source=\"trino\"}` to 0 while continuing to serve "
        "`ledgerflow_exporter_up{source=\"postgres\"}` == 1 without failing scrapes."
    ),
    restoration=(
        "Restarts `iceberg-rest`, waits until Trino resolves Iceberg catalog metadata again, "
        "and verifies `ledgerflow_exporter_up{source=\"trino\"}` returns to 1 with publications intact."
    ),
)


@dataclass(frozen=True)
class _CatalogDrillState:
    catalog_running: bool
    trino_catalog_ok: bool
    exporter_postgres_up: float | None
    exporter_trino_up: float | None
    publications_count: int


def run_catalog_down_drill(
    *,
    yes: bool,
    compose: common.ComposeClient,
    store: OpsStore,
    ops_source: OpsMetricsSource,
    warehouse_factory: Callable[[], Warehouse],
    recovery_timeout_s: float = 60.0,
    clock_fn: Callable[[], float] = time.monotonic,
    sleep_fn: Callable[[float], None] = time.sleep,
    out: TextIO | None = None,
    err: TextIO | None = None,
) -> int:
    prober = StreamMetricsProber(
        warehouse_factory=warehouse_factory,
        bootstrap_servers=None,
    )
    collector = LedgerFlowMetricsCollector(
        ops_source=ops_source,
        stream_prober=prober,
        cache_ttl_seconds=0.0,
    )

    def _probe_catalog() -> bool:
        try:
            wh = warehouse_factory()
            wh.table_exists(SCHEMA_BRONZE, "ingest_manifest")
            return True
        except Exception:
            return False

    def _scrape_up() -> tuple[float | None, float | None]:
        collector.invalidate_cache()
        samples = common.parse_prometheus_samples(render_metrics_text(collector).decode("utf-8"))
        pg_up = common.lookup_sample(samples, "ledgerflow_exporter_up", {"source": "postgres"})
        trino_up = common.lookup_sample(samples, "ledgerflow_exporter_up", {"source": "trino"})
        return pg_up, trino_up

    def _snapshot() -> _CatalogDrillState:
        running = compose.is_service_running(CATALOG_SERVICE, profiles=CORE_PROFILES)
        cat_ok = _probe_catalog()
        pg_up, trino_up = _scrape_up()
        pubs = len(store.get_current_publications())
        return _CatalogDrillState(
            catalog_running=running,
            trino_catalog_ok=cat_ok,
            exporter_postgres_up=pg_up,
            exporter_trino_up=trino_up,
            publications_count=pubs,
        )

    def record_before() -> _CatalogDrillState:
        store.migrate()
        state = _snapshot()
        common.expect(state.catalog_running, f"{CATALOG_SERVICE} is not running before drill")
        common.expect(state.trino_catalog_ok, "Trino Iceberg catalog lookup failed before drill")
        common.expect(
            state.exporter_postgres_up == 1.0 and state.exporter_trino_up == 1.0,
            f"exporter sources not healthy before drill "
            f"(postgres={state.exporter_postgres_up}, trino={state.exporter_trino_up})",
        )
        return state

    def inject_and_detect(_before: _CatalogDrillState) -> list[str]:
        compose.stop_service(CATALOG_SERVICE, profiles=CORE_PROFILES)
        common.wait_until(
            lambda: not compose.is_service_running(CATALOG_SERVICE, profiles=CORE_PROFILES),
            description=f"{CATALOG_SERVICE} to stop",
            timeout_s=20.0,
            interval_s=0.5,
            clock=clock_fn,
            sleep=sleep_fn,
        )
        common.wait_until(
            lambda: not _probe_catalog(),
            description="Trino Iceberg catalog lookup to fail while iceberg-rest is stopped",
            timeout_s=20.0,
            interval_s=0.5,
            clock=clock_fn,
            sleep=sleep_fn,
        )
        pg_up, trino_up = _scrape_up()
        common.expect(
            trino_up == 0.0,
            f"expected ledgerflow_exporter_up{{source='trino'}} == 0.0 during outage, got {trino_up}",
        )
        common.expect(
            pg_up == 1.0,
            f"expected exporter to keep serving postgres metrics (up == 1.0) during catalog outage, "
            f"got {pg_up}",
        )
        return [
            f"{CATALOG_SERVICE} stopped and Trino Iceberg catalog queries failed as expected",
            "exporter reported ledgerflow_exporter_up{source='trino'}=0.0 while keeping postgres=1.0",
        ]

    def restore(_before: _CatalogDrillState) -> None:
        compose.start_service(CATALOG_SERVICE, profiles=CORE_PROFILES)
        common.wait_until(
            lambda: compose.is_service_running(CATALOG_SERVICE, profiles=CORE_PROFILES),
            description=f"{CATALOG_SERVICE} container to start",
            timeout_s=recovery_timeout_s,
            interval_s=1.0,
            clock=clock_fn,
            sleep=sleep_fn,
        )
        common.wait_until(
            _probe_catalog,
            description="Trino Iceberg catalog queries to succeed after restarting iceberg-rest",
            timeout_s=recovery_timeout_s,
            interval_s=1.0,
            clock=clock_fn,
            sleep=sleep_fn,
        )

    def record_after(_before: _CatalogDrillState) -> _CatalogDrillState:
        return _snapshot()

    def verify_restored(before: _CatalogDrillState, after: _CatalogDrillState) -> None:
        common.expect(after.catalog_running, f"{CATALOG_SERVICE} is not running after restoration")
        common.expect(after.trino_catalog_ok, "Trino Iceberg catalog lookup still failing after restoration")
        common.expect(
            after.exporter_postgres_up == 1.0 and after.exporter_trino_up == 1.0,
            f"exporter sources did not recover (postgres={after.exporter_postgres_up}, "
            f"trino={after.exporter_trino_up})",
        )
        common.expect(
            after.publications_count == before.publications_count,
            f"current_publications count changed ({before.publications_count} -> "
            f"{after.publications_count})",
        )

    def build_rows(before: _CatalogDrillState, after: _CatalogDrillState) -> list[common.TableRow]:
        return [
            common.TableRow("iceberg-rest running", str(before.catalog_running), str(after.catalog_running)),
            common.TableRow(
                "Trino Iceberg catalog ok",
                str(before.trino_catalog_ok),
                str(after.trino_catalog_ok),
            ),
            common.TableRow(
                "exporter_up{source=postgres}",
                str(before.exporter_postgres_up),
                str(after.exporter_postgres_up),
            ),
            common.TableRow(
                "exporter_up{source=trino}",
                str(before.exporter_trino_up),
                str(after.exporter_trino_up),
            ),
            common.TableRow(
                "ops.current_publications",
                str(before.publications_count),
                str(after.publications_count),
            ),
        ]

    return common.execute_drill(
        SPEC,
        yes=yes,
        record_before=record_before,
        inject_and_detect=inject_and_detect,
        restore=restore,
        record_after=record_after,
        verify_restored=verify_restored,
        build_rows=build_rows,
        out=out,
        err=err,
    )


def main(argv: list[str] | None = None) -> int:
    parser = common.build_drill_arg_parser(SPEC)
    args = parser.parse_args(argv)
    if not args.yes:
        return run_catalog_down_drill(
            yes=False,
            compose=None,  # type: ignore[arg-type]
            store=None,  # type: ignore[arg-type]
            ops_source=None,  # type: ignore[arg-type]
            warehouse_factory=lambda: None,  # type: ignore[return-value]
        )
    env_file: Path = args.env_file
    compose = common.ComposeClient(compose_file=args.compose_file, env_file=env_file)
    pg_store = PostgresOpsStore.from_env(env_file)
    ops_source = PostgresOpsMetricsSource.from_env(env_file)
    return run_catalog_down_drill(
        yes=True,
        compose=compose,
        store=pg_store,
        ops_source=ops_source,
        warehouse_factory=lambda: TrinoWarehouse.from_env(env_file),
    )


if __name__ == "__main__":
    sys.exit(main())
