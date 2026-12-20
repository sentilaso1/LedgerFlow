"""Provision Superset content through its REST API: database connection, certified datasets, charts, dashboard.

Idempotent: every object is looked up by name (dashboard by slug) and updated in place, so running it again
creates nothing new. Column descriptions are copied from the dbt model yml files.

Environment: SUPERSET_URL, SUPERSET_ADMIN_USER, SUPERSET_ADMIN_PASSWORD, TRINO_URI, DBT_MARTS_DIR.
"""
from __future__ import annotations

import glob
import json
import os
import sys
import time

import requests
import yaml

BASE = os.environ.get("SUPERSET_URL", "http://localhost:8088").rstrip("/")
ADMIN_USER = os.environ.get("SUPERSET_ADMIN_USER", "admin")
ADMIN_PASSWORD = os.environ["SUPERSET_ADMIN_PASSWORD"]
TRINO_URI = os.environ.get("TRINO_URI", "trino://ledgerflow@trino:8080/iceberg")
DBT_MARTS_DIR = os.environ.get("DBT_MARTS_DIR", "/dbt_marts")

DB_NAME = "LedgerFlow Lakehouse"
SCHEMA = "marts"
DASHBOARD_TITLE = "Banking System Health"
DASHBOARD_SLUG = "banking-system-health"
CERTIFICATION = {
    "certified_by": "LedgerFlow data platform",
    "details": "Reconciled to FDIC aggregates; see dbt tests",
}


class ApiError(RuntimeError):
    pass


class Api:
    def __init__(self) -> None:
        self.s = requests.Session()
        self.headers: dict[str, str] = {}

    def login(self) -> None:
        deadline = time.time() + 120
        while True:
            try:
                r = self.s.post(
                    f"{BASE}/api/v1/security/login",
                    json={"username": ADMIN_USER, "password": ADMIN_PASSWORD, "provider": "db", "refresh": True},
                    timeout=30,
                )
                if r.ok:
                    break
                err = f"{r.status_code} {r.text[:200]}"
            except requests.RequestException as exc:
                err = str(exc)
            if time.time() > deadline:
                raise ApiError(f"login failed: {err}")
            time.sleep(3)
        token = r.json()["access_token"]
        self.headers = {"Authorization": f"Bearer {token}", "Referer": BASE}
        csrf = self.s.get(f"{BASE}/api/v1/security/csrf_token/", headers=self.headers, timeout=30)
        csrf.raise_for_status()
        self.headers["X-CSRFToken"] = csrf.json()["result"]

    def call(self, method: str, path: str, **kw):
        r = self.s.request(method, f"{BASE}/api/v1/{path}", headers=self.headers, timeout=300, **kw)
        if not r.ok:
            raise ApiError(f"{method} {path} -> {r.status_code}: {r.text[:800]}")
        return r.json() if r.content else {}

    def find(self, resource: str, col: str, value: str, extra_filters: str = "") -> dict | None:
        q = f"(filters:!((col:{col},opr:eq,value:'{value}'){extra_filters}),page_size:100)"
        rows = self.call("GET", resource + "/", params={"q": q})["result"]
        if len(rows) > 1:
            raise ApiError(f"{resource}: {len(rows)} objects named {value!r}; expected at most one")
        return rows[0] if rows else None


# ---------------------------------------------------------------------------------------------- dbt docs

def load_dbt_docs() -> dict[str, dict]:
    """model name -> {"description": str, "columns": {name: description}} from the dbt yml files."""
    docs: dict[str, dict] = {}
    for path in glob.glob(os.path.join(DBT_MARTS_DIR, "*.yml")):
        with open(path, encoding="utf-8") as fh:
            for model in (yaml.safe_load(fh) or {}).get("models", []):
                docs[model["name"]] = {
                    "description": " ".join(str(model.get("description", "")).split()),
                    "columns": {c["name"]: " ".join(str(c.get("description", "")).split())
                                for c in model.get("columns", []) if c.get("description")},
                }
    return docs


# ---------------------------------------------------------------------------------------------- metrics

def _ratio(num: str, den: str) -> str:
    return f"100e0 * CAST(SUM({num}) AS DOUBLE) / NULLIF(CAST(SUM({den}) AS DOUBLE), 0)"


AGG_METRICS = [
    ("institutions", "Institutions", "SUM(institutions)", ",d", "Institutions filing a call report."),
    ("total_assets_bn", "Total assets ($bn)", "SUM(total_assets) / 1e6", ",.1f",
     "Sum of assets, USD billions (source is USD thousands)."),
    ("total_deposits_bn", "Total deposits ($bn)", "SUM(total_deposits) / 1e6", ",.1f", "Sum of deposits, USD billions."),
    ("roa_pct", "ROA % (annualized)", _ratio("net_income_annualized", "total_assets"), ".2f",
     "Annualized net income / total assets, from sums (asset-weighted)."),
    ("equity_to_assets_pct", "Equity / assets %", _ratio("total_equity", "total_assets"), ".2f",
     "Total equity / total assets, from sums."),
    ("noncurrent_to_assets_pct", "Noncurrent assets / assets %",
     _ratio("noncurrent_assets", "assets_reporting_noncurrent"), ".2f",
     "Noncurrent assets / assets of institutions that report them, from sums."),
    ("loans_to_deposits_pct", "Net loans / deposits %", _ratio("total_loans", "total_deposits"), ".2f",
     "Net loans / deposits, from sums."),
    ("uninsured_deposits_pct", "Uninsured deposits %",
     _ratio("uninsured_deposits", "deposits_reporting_uninsured"), ".2f",
     "Uninsured deposits / deposits of institutions that report them, from sums."),
]
FAILURE_METRICS = [
    ("failures", "Bank failures", "SUM(failures_in_quarter)", ",d", "FAILURE records dated in the period."),
    ("failed_assets_bn", "Assets of failed banks ($bn)", "SUM(failed_assets_in_quarter) / 1e6", ",.1f",
     "Assets of the failed banks at their last report, USD billions."),
]
RAW_FAILURE_METRICS = [
    ("failures", "Bank failures", "COUNT(CASE WHEN restype = 'FAILURE' THEN 1 END)", ",d", "FAILURE records (not assistance)."),
    ("failed_assets_bn", "Assets of failed banks ($bn)",
     "CAST(SUM(CASE WHEN restype = 'FAILURE' THEN qbfasset END) AS DOUBLE) / 1e6", ",.1f",
     "Assets of failed banks, USD billions."),
]

DATASETS = {
    "agg_banking_quarter": {"dttm": "repdte", "metrics": AGG_METRICS + FAILURE_METRICS},
    "agg_banking_state_quarter": {"dttm": "repdte", "metrics": AGG_METRICS},
    "agg_banking_size_quarter": {"dttm": "repdte", "metrics": AGG_METRICS + [
        ("size_class_rank", "Size class #", "MIN(size_class_order)", "d", "1 = smallest class; sort key for tables.")]},
    "fct_bank_failure": {"dttm": "faildate", "metrics": RAW_FAILURE_METRICS},
}


def provision_database(api: Api) -> int:
    body = {
        "database_name": DB_NAME,
        "sqlalchemy_uri": TRINO_URI,
        "expose_in_sqllab": True,
        "allow_dml": False,
        "allow_ctas": False,
        "allow_cvas": False,
    }
    existing = api.find("database", "database_name", DB_NAME)
    if existing:
        api.call("PUT", f"database/{existing['id']}", json=body)
        return existing["id"]
    return api.call("POST", "database/", json=body)["id"]


def provision_dataset(api: Api, db_id: int, table: str, spec: dict, docs: dict) -> int:
    existing = api.find("dataset", "table_name", table, extra_filters=f",(col:schema,opr:eq,value:{SCHEMA})")
    if existing:
        ds_id = existing["id"]
    else:
        ds_id = api.call("POST", "dataset/", json={"database": db_id, "schema": SCHEMA, "table_name": table})["id"]
    api.call("PUT", f"dataset/{ds_id}", params={"override_columns": "true"}, json={})  # sync columns from Trino
    current = api.call("GET", f"dataset/{ds_id}")["result"]
    col_docs = docs.get(table, {}).get("columns", {})
    columns = []
    for c in current["columns"]:
        item = {"id": c["id"], "column_name": c["column_name"], "type": c.get("type"),
                "is_dttm": c["column_name"] == spec["dttm"] or c.get("is_dttm", False),
                "filterable": True, "groupby": True, "expression": c.get("expression") or ""}
        if c["column_name"] in col_docs:
            item["description"] = col_docs[c["column_name"]]
        columns.append(item)
    by_name = {m["metric_name"]: m["id"] for m in current["metrics"]}
    metrics = []
    for name, verbose, expression, fmt, description in spec["metrics"]:
        item = {"metric_name": name, "verbose_name": verbose, "expression": expression, "d3format": fmt,
                "description": description,
                "extra": json.dumps({"certification": CERTIFICATION})}
        if name in by_name:
            item["id"] = by_name[name]
        metrics.append(item)
    api.call("PUT", f"dataset/{ds_id}", json={
        "description": docs.get(table, {}).get("description", ""),
        "main_dttm_col": spec["dttm"],
        "extra": json.dumps({"certification": CERTIFICATION}),
        "columns": columns,
        "metrics": metrics,
    })
    return ds_id


# ---------------------------------------------------------------------------------------------- charts

def temporal_filter() -> dict:
    return {"expressionType": "SIMPLE", "subject": "repdte", "operator": "TEMPORAL_RANGE",
            "comparator": "No filter", "clause": "WHERE"}


def latest_filter(table: str) -> dict:
    # is_latest_quarter is a column of the certified marts (Superset forbids sub-queries in custom SQL)
    return {"expressionType": "SIMPLE", "clause": "WHERE", "subject": "is_latest_quarter", "operator": "==",
            "comparator": True}


def _query(adhoc: list[dict], columns: list, metrics: list, orderby: list | None = None,
           row_limit: int = 10000, grain: str | None = None) -> dict:
    filters, where = [], []
    for f in adhoc:
        if f["expressionType"] == "SIMPLE":
            filters.append({"col": f["subject"], "op": f["operator"], "val": f["comparator"]})
        else:
            where.append(f"({f['sqlExpression']})")
    return {
        "filters": filters,
        "extras": {"where": " AND ".join(where), "having": "", "time_grain_sqla": grain},
        "columns": columns,
        "metrics": metrics,
        "orderby": orderby or [],
        "row_limit": row_limit,
        "series_limit": 0,
        "order_desc": True,
        "url_params": {},
        "custom_params": {},
        "custom_form_data": {},
        "annotation_layers": [],
        "applied_time_extras": {},
        "time_offsets": [],
    }


def _x_axis(grain: str) -> dict:
    return {"columnType": "BASE_AXIS", "sqlExpression": "repdte", "label": "repdte",
            "expressionType": "SQL", "timeGrain": grain}


def chart_kpi(ds_id: int, table: str, metric: str, sub: str) -> tuple[dict, list[dict]]:
    adhoc = [latest_filter(table)]
    form = {"viz_type": "big_number_total", "metric": metric, "adhoc_filters": adhoc,
            "header_font_size": 0.4, "subheader_font_size": 0.2, "subheader": sub,
            "y_axis_format": "SMART_NUMBER", "time_format": "smart_date", "force_timestamp_formatting": False}
    return form, [_query(adhoc, [], [metric], row_limit=1)]


def chart_line(metrics: list[str], groupby: list[str], grain: str = "P3M", viz: str = "echarts_timeseries_line",
               stack: str | None = None, y_fmt: str = "SMART_NUMBER") -> tuple[dict, list[dict]]:
    adhoc = [temporal_filter()]
    form = {"viz_type": viz, "x_axis": "repdte", "time_grain_sqla": grain, "metrics": metrics, "groupby": groupby,
            "adhoc_filters": adhoc, "row_limit": 10000, "show_legend": True, "legendType": "scroll",
            "legendOrientation": "top", "y_axis_format": y_fmt, "x_axis_time_format": "%Y",
            "rich_tooltip": True, "tooltipTimeFormat": "%Y-%m-%d", "zoomable": True, "markerEnabled": False,
            "truncateYAxis": False, "y_axis_bounds": [None, None], "seriesType": "line"}
    if stack:
        form.update({"stack": stack, "opacity": 0.7, "show_extra_controls": True})
    q = _query(adhoc, [_x_axis(grain)] + groupby, metrics, grain=grain)
    return form, [q]


def chart_mixed(grain: str, bar_metric: str, line_metric: str) -> tuple[dict, list[dict]]:
    adhoc = [temporal_filter()]
    form = {"viz_type": "mixed_timeseries", "x_axis": "repdte", "time_grain_sqla": grain,
            "metrics": [bar_metric], "groupby": [], "adhoc_filters": adhoc, "seriesType": "bar", "yAxisIndex": 0,
            "metrics_b": [line_metric], "groupby_b": [], "adhoc_filters_b": adhoc, "seriesTypeB": "line",
            "yAxisIndexB": 1, "row_limit": 10000, "row_limit_b": 10000, "show_legend": True,
            "rich_tooltip": True, "zoomable": True, "x_axis_time_format": "%Y", "truncateYAxis": False,
            "y_axis_format": "SMART_NUMBER", "y_axis_format_secondary": "SMART_NUMBER"}
    qa = _query(adhoc, [_x_axis(grain)], [bar_metric], grain=grain)
    qb = _query(adhoc, [_x_axis(grain)], [line_metric], grain=grain)
    return form, [qa, qb]


def chart_table(table: str, groupby: list[str], metrics: list[str], sort_col: str, sort_asc: bool,
                limit: int = 100) -> tuple[dict, list[dict]]:
    adhoc = [latest_filter(table)]
    form = {"viz_type": "table", "query_mode": "aggregate", "groupby": groupby, "metrics": metrics,
            "all_columns": [], "adhoc_filters": adhoc, "row_limit": limit, "order_desc": not sort_asc,
            "table_timestamp_format": "smart_date", "include_search": True, "page_length": 0,
            "show_cell_bars": False, "color_pn": False, "allow_render_html": False,
            "percent_metrics": [], "server_pagination": False}
    if sort_col in metrics:
        form["timeseries_limit_metric"] = sort_col
    else:
        form["order_by_cols"] = [json.dumps([sort_col, sort_asc])]
    return form, [_query(adhoc, groupby, metrics, orderby=[[sort_col, sort_asc]], row_limit=limit)]


def chart_country_map(table: str, metric: str) -> tuple[dict, list[dict]]:
    adhoc = [latest_filter(table)]
    form = {"viz_type": "country_map", "select_country": "usa", "entity": "iso_code", "metric": metric,
            "adhoc_filters": adhoc, "row_limit": 1000, "number_format": ".2f",
            "linear_color_scheme": "blue_white_yellow", "country_fieldtype": "cca2"}
    return form, [_query(adhoc, ["iso_code"], [metric], row_limit=1000)]


def upsert_chart(api: Api, name: str, ds_id: int, built: tuple[dict, list[dict]], dashboard_id: int) -> int:
    form, queries = built
    form = {**form, "datasource": f"{ds_id}__table"}
    context = {"datasource": {"id": ds_id, "type": "table"}, "force": False, "queries": queries,
               "form_data": form, "result_format": "json", "result_type": "full"}
    body = {"slice_name": name, "viz_type": form["viz_type"], "datasource_id": ds_id, "datasource_type": "table",
            "params": json.dumps(form), "query_context": json.dumps(context), "dashboards": [dashboard_id],
            "cache_timeout": 3600}
    existing = api.find("chart", "slice_name", name)
    if existing:
        api.call("PUT", f"chart/{existing['id']}", json=body)
        return existing["id"]
    return api.call("POST", "chart/", json=body)["id"]


# ---------------------------------------------------------------------------------------------- dashboard

DESCRIPTION_MD = """## Banking System Health

US FDIC-insured institutions, quarterly call reports from 1984 to the latest published quarter. All figures come
from `marts.agg_banking_*`, computed from sums over institutions and reconciled to FDIC's own aggregates
(row counts and exact asset and deposit totals for every report date; see the dbt tests).

**Units.** Money is USD billions (source is USD thousands). Ratios are percent. **ROA** is annualized net income
divided by total assets (income in call reports is year to date, so it is scaled by 4 / quarter number).
**Equity / assets** is total equity capital. **Noncurrent / assets** is assets 90+ days past due or nonaccrual
(plus other real estate owned) over the assets of institutions that report them. Ratios are asset-weighted
industry figures, not averages of bank ratios.

**Controls.** The big numbers, the map and the latest-quarter tables always show the newest quarter. The quarter
range filter applies to the time series. The state filter applies to the state-based charts, the size filter to the
size-class charts; the failures chart is industry-wide. Failures are attributed to the calendar quarter or year of
the failure date; assistance transactions are not counted."""


def build_layout(chart_ids: dict[str, int], names: dict[str, str]) -> dict:
    rows = [
        [("md", 12, 24)],
        [("kpi_assets", 3, 18), ("kpi_inst", 3, 18), ("kpi_roa", 2, 18), ("kpi_equity", 2, 18), ("kpi_nc", 2, 18)],
        [("inst_ts", 6, 40), ("assets_ts", 6, 40)],
        [("fail_ts", 6, 40), ("roa_nc_ts", 6, 40)],
        [("map", 6, 50), ("state_table", 6, 50)],
        [("size_assets", 6, 40), ("size_inst", 6, 40)],
        [("size_table", 12, 30)],
    ]
    layout: dict = {
        "DASHBOARD_VERSION_KEY": "v2",
        "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
        "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [], "parents": ["ROOT_ID"]},
        "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": DASHBOARD_TITLE}},
    }
    for i, row in enumerate(rows, start=1):
        row_id = f"ROW-{i}"
        layout["GRID_ID"]["children"].append(row_id)
        layout[row_id] = {"type": "ROW", "id": row_id, "children": [], "parents": ["ROOT_ID", "GRID_ID"],
                          "meta": {"background": "BACKGROUND_TRANSPARENT"}}
        for key, width, height in row:
            if key == "md":
                comp_id = "MARKDOWN-description"
                layout[comp_id] = {"type": "MARKDOWN", "id": comp_id, "children": [],
                                   "parents": ["ROOT_ID", "GRID_ID", row_id],
                                   "meta": {"width": width, "height": height, "code": DESCRIPTION_MD}}
            else:
                comp_id = f"CHART-{key}"
                layout[comp_id] = {"type": "CHART", "id": comp_id, "children": [],
                                   "parents": ["ROOT_ID", "GRID_ID", row_id],
                                   "meta": {"width": width, "height": height, "chartId": chart_ids[key],
                                            "sliceName": names[key]}}
            layout[row_id]["children"].append(comp_id)
    return layout


def native_filters(ds_ids: dict[str, int], chart_ids: dict[str, int]) -> list[dict]:
    def scope(excluded_keys: list[str]) -> dict:
        return {"rootPath": ["ROOT_ID"], "excluded": [chart_ids[k] for k in excluded_keys]}

    latest_only = ["kpi_assets", "kpi_inst", "kpi_roa", "kpi_equity", "kpi_nc", "map", "state_table", "size_table"]
    select_controls = {"multiSelect": True, "enableEmptyFilter": False, "defaultToFirstItem": False,
                       "inverseSelection": False, "searchAllOptions": False, "sortAscending": True}
    base = {"cascadeParentIds": [], "type": "NATIVE_FILTER", "description": "",
            "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}}}
    return [
        {**base, "id": "NATIVE_FILTER-quarter", "name": "Quarter", "filterType": "filter_time", "targets": [{}],
         "controlValues": {}, "scope": scope(latest_only)},
        {**base, "id": "NATIVE_FILTER-state", "name": "State", "filterType": "filter_select",
         "targets": [{"datasetId": ds_ids["agg_banking_state_quarter"], "column": {"name": "state_name"}}],
         "controlValues": select_controls,
         "scope": scope(["fail_ts", "size_assets", "size_inst", "size_table"])},
        {**base, "id": "NATIVE_FILTER-size", "name": "Size class", "filterType": "filter_select",
         "targets": [{"datasetId": ds_ids["agg_banking_size_quarter"], "column": {"name": "asset_size_class"}}],
         "controlValues": select_controls,
         "scope": scope([k for k in chart_ids if k not in ("size_assets", "size_inst", "size_table")])},
    ]


def provision_dashboard(api: Api, ds_ids: dict[str, int]) -> tuple[int, dict[str, int]]:
    existing = api.find("dashboard", "slug", DASHBOARD_SLUG)
    if existing:
        dash_id = existing["id"]
    else:
        dash_id = api.call("POST", "dashboard/", json={"dashboard_title": DASHBOARD_TITLE, "slug": DASHBOARD_SLUG,
                                                       "published": True})["id"]
    state, size, ind = (ds_ids["agg_banking_state_quarter"], ds_ids["agg_banking_size_quarter"],
                        ds_ids["agg_banking_quarter"])
    st = "agg_banking_state_quarter"
    specs = {
        "kpi_assets": ("Total assets ($bn), latest quarter", state, chart_kpi(state, st, "total_assets_bn", "Total assets, USD bn")),
        "kpi_inst": ("Institutions, latest quarter", state, chart_kpi(state, st, "institutions", "FDIC-insured institutions")),
        "kpi_roa": ("ROA %, latest quarter", state, chart_kpi(state, st, "roa_pct", "Annualized, percent of assets")),
        "kpi_equity": ("Equity / assets %, latest quarter", state, chart_kpi(state, st, "equity_to_assets_pct", "Percent of assets")),
        "kpi_nc": ("Noncurrent assets / assets %, latest quarter", state,
                   chart_kpi(state, st, "noncurrent_to_assets_pct", "Percent of assets")),
        "inst_ts": ("Institutions over time", state, chart_line(["institutions"], [], y_fmt=",d")),
        "assets_ts": ("Total assets over time ($bn)", state, chart_line(["total_assets_bn"], [], y_fmt=",.0f")),
        "fail_ts": ("Bank failures per year and assets of failed banks ($bn)", ind,
                    chart_mixed("P1Y", "failures", "failed_assets_bn")),
        "roa_nc_ts": ("ROA % and noncurrent assets %", state,
                      chart_line(["roa_pct", "noncurrent_to_assets_pct"], [], y_fmt=".2f")),
        "map": ("ROA % by state, latest quarter", state, chart_country_map(st, "roa_pct")),
        "state_table": ("States, latest quarter", state,
                        chart_table(st, ["state_name"], ["institutions", "total_assets_bn", "roa_pct",
                                                         "equity_to_assets_pct", "noncurrent_to_assets_pct"],
                                    "total_assets_bn", False)),
        "size_assets": ("Share of assets by size class", size,
                        chart_line(["total_assets_bn"], ["asset_size_class"], viz="echarts_area", stack="Expand")),
        "size_inst": ("Share of institutions by size class", size,
                      chart_line(["institutions"], ["asset_size_class"], viz="echarts_area", stack="Expand")),
        "size_table": ("Size classes, latest quarter", size,
                       chart_table("agg_banking_size_quarter", ["asset_size_class"],
                                   ["size_class_rank", "institutions", "total_assets_bn", "roa_pct",
                                    "equity_to_assets_pct", "noncurrent_to_assets_pct"], "size_class_rank", True)),
    }
    chart_ids: dict[str, int] = {}
    names: dict[str, str] = {}
    for key, (name, ds_id, built) in specs.items():
        chart_ids[key] = upsert_chart(api, name, ds_id, built, dash_id)
        names[key] = name
    metadata = {
        "native_filter_configuration": native_filters(ds_ids, chart_ids),
        "refresh_frequency": 0, "color_scheme": "", "label_colors": {}, "shared_label_colors": [],
        "map_label_colors": {}, "color_scheme_domain": [], "expanded_slices": {}, "timed_refresh_immune_slices": [],
        "default_filters": "{}", "chart_configuration": {},
    }
    api.call("PUT", f"dashboard/{dash_id}", json={
        "dashboard_title": DASHBOARD_TITLE, "slug": DASHBOARD_SLUG, "published": True,
        "position_json": json.dumps(build_layout(chart_ids, names)),
        "json_metadata": json.dumps(metadata),
    })
    return dash_id, chart_ids


def main() -> int:
    api = Api()
    api.login()
    docs = load_dbt_docs()
    db_id = provision_database(api)
    ds_ids = {t: provision_dataset(api, db_id, t, spec, docs) for t, spec in DATASETS.items()}
    dash_id, chart_ids = provision_dashboard(api, ds_ids)
    print(json.dumps({"database": db_id, "datasets": ds_ids, "dashboard": dash_id, "charts": chart_ids}))
    print(f"dashboard: {BASE}/superset/dashboard/{DASHBOARD_SLUG}/")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ApiError as exc:
        print(f"provisioning failed: {exc}", file=sys.stderr)
        sys.exit(1)
