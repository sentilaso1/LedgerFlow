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


def count(api: Api, resource: str) -> int:
    return api.call("GET", resource + "/", params={"q": "(page_size:1)"})["count"]


def main() -> int:
    api = Api()
    api.login()
    print("counts:", {r: count(api, r) for r in ("database", "dataset", "chart", "dashboard")})
    dash = api.find("dashboard", "slug", "banking-system-health")
    charts = api.call("GET", f"dashboard/{dash['id']}/charts")["result"]
    failed = 0
    kpis: dict[str, float] = {}
    for c in sorted(charts, key=lambda c: c["id"]):
        try:
            res = api.call("GET", f"chart/{c['id']}/data/")["result"]
            rows = sum(len(q["data"]) for q in res)
            err = next((q.get("error") for q in res if q.get("error")), None)
            status = "OK" if rows and not err else f"FAIL {err}"
            if status != "OK":
                failed += 1
            print(f"chart {c['id']:>3} {c['slice_name'][:55]:<55} rows={rows:<5} {status}")
            if c["slice_name"].endswith("latest quarter") and rows == 1:
                kpis[c["slice_name"]] = list(res[0]["data"][0].values())[0]
        except Exception as exc:  # noqa: BLE001 - report every chart, then fail
            failed += 1
            print(f"chart {c['id']:>3} {c['slice_name'][:55]:<55} ERROR {exc}")

    u = urlparse(TRINO_URI)
    cur = trino.dbapi.connect(host=u.hostname, port=u.port, user=u.username, catalog="iceberg",
                              schema="marts").cursor()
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
    print(f"dashboard: {BASE}/superset/dashboard/banking-system-health/ (charts={len(charts)})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
