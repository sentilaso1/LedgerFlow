"""Check the provisioned content: object counts, every chart's data through the API, KPIs vs a direct Trino query.

Run: docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile bi exec superset \
         python /provision/verify.py
Exit code 1 if any chart errors or returns no rows, or a KPI differs from Trino.
"""
from __future__ import annotations

import os
import sys
from urllib.parse import urlparse

import trino

sys.path.insert(0, os.path.dirname(__file__))
from provision import BASE, TRINO_URI, Api  # noqa: E402

DASHBOARD_SLUGS = ("banking-system-health", "company-financials-explorer")


def count(api: Api, resource: str) -> int:
    return api.call("GET", resource + "/", params={"q": "(page_size:1)"})["count"]


def main() -> int:
    api = Api()
    api.login()
    print("counts:", {r: count(api, r) for r in ("database", "dataset", "chart", "dashboard")})
    failed = 0
    kpis: dict[str, float] = {}
    company_kpis: dict[str, float] = {}
    total_charts = 0
    u = urlparse(TRINO_URI)
    schema = os.environ.get("BI_SCHEMA", "published")
    cur = trino.dbapi.connect(host=u.hostname, port=u.port, user=u.username, catalog="iceberg", schema=schema).cursor()
    cur.execute("SHOW TABLES LIKE 'agg_company_annual'")
    has_sec = bool(cur.fetchall())
    slugs = DASHBOARD_SLUGS if has_sec else DASHBOARD_SLUGS[:1]
    if not has_sec:
        print(f"dashboard {DASHBOARD_SLUGS[1]}: skipped, no SEC tables in {schema}")
    for slug in slugs:
        dash = api.find("dashboard", "slug", slug)
        if dash is None:
            failed += 1
            print(f"dashboard {slug}: MISSING")
            continue
        charts = api.call("GET", f"dashboard/{dash['id']}/charts")["result"]
        total_charts += len(charts)
        print(f"dashboard {slug}: {len(charts)} charts")
        for c in sorted(charts, key=lambda c: c["id"]):
            try:
                res = api.call("GET", f"chart/{c['id']}/data/")["result"]
                rows = sum(len(q["data"]) for q in res)
                err = next((q.get("error") for q in res if q.get("error")), None)
                status = "OK" if rows and not err else f"FAIL {err}"
                if status != "OK":
                    failed += 1
                print(f"chart {c['id']:>3} {c['slice_name'][:55]:<55} rows={rows:<5} {status}")
                if slug == DASHBOARD_SLUGS[0] and c["slice_name"].endswith("latest quarter") and rows == 1:
                    kpis[c["slice_name"]] = list(res[0]["data"][0].values())[0]
                if slug == DASHBOARD_SLUGS[1] and c["slice_name"] == "Companies, latest fiscal year" and rows == 1:
                    company_kpis[c["slice_name"]] = list(res[0]["data"][0].values())[0]
            except Exception as exc:  # noqa: BLE001 - report every chart, then fail
                failed += 1
                print(f"chart {c['id']:>3} {c['slice_name'][:55]:<55} ERROR {exc}")

    cur.execute("""SELECT institutions, CAST(total_assets AS DOUBLE) / 1e6, roa_pct, equity_to_assets_pct,
                          noncurrent_assets_to_assets_pct, repdte
                   FROM agg_banking_quarter WHERE repdte = (SELECT MAX(repdte) FROM agg_banking_quarter)""")
    inst, assets, roa, eq, nc, repdte = cur.fetchone()
    expected = {"Institutions": inst, "Total assets ($bn)": assets, "ROA %": float(roa),
                "Equity / assets %": float(eq), "Noncurrent assets / assets %": float(nc)}
    print(f"KPIs vs Trino agg_banking_quarter for {repdte}:")
    for name, want in expected.items():
        key = next(k for k in kpis if k.startswith(name))
        got = kpis[key]
        ok = abs(float(got) - float(want)) < 1e-6 * max(1.0, abs(float(want)))
        failed += 0 if ok else 1
        print(f"  {name:<30} superset={got!s:<22} trino={want!s:<22} {'MATCH' if ok else 'DIFF'}")
    if has_sec:
        cur.execute("SELECT COUNT(DISTINCT cik) FROM agg_company_annual WHERE is_latest_fiscal_year AND is_plausible")
        want = cur.fetchone()[0]
        got = company_kpis.get("Companies, latest fiscal year")
        ok = got is not None and float(got) == float(want)
        failed += 0 if ok else 1
        print(f"  {'Companies, latest fiscal year':<30} superset={got!s:<22} trino={want!s:<22} {'MATCH' if ok else 'DIFF'}")
    for slug in slugs:
        print(f"dashboard: {BASE}/superset/dashboard/{slug}/")
    print(f"charts checked: {total_charts}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
