"""Provision the Crypto Market Intraday dashboard on the ClickHouse serving copy, and check it.

Run by serve.sh after provision.py. Skipped when ClickHouse is not running (compose profile `serve`), so the other
dashboards do not depend on it. Reads as the user `bi`, which can only select from the stable views in `serving`.

Check: docker compose --env-file .env -f infra/docker-compose.yml --profile core --profile serve --profile bi \
           exec superset python /provision/provision_serving.py --check
Exit code 1 if a chart errors or returns no rows, or a big number differs from ClickHouse asked directly.

Environment: CLICKHOUSE_URI (clickhousedb://user:password@host:port/serving) and those of provision.py.
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import unquote, urlparse

sys.path.insert(0, os.path.dirname(__file__))
from provision import BASE, Api, _query, upsert_chart  # noqa: E402

CLICKHOUSE_URI = os.environ.get("CLICKHOUSE_URI", "")
DB_NAME = "LedgerFlow Serving (ClickHouse)"
SCHEMA = "serving"
TABLE = "bars_1m"
TIME = "bar_minute"
TITLE = "Crypto Market Intraday"
SLUG = "crypto-market-intraday"
COLORS = {"BTC-USD": "#E07B00", "ETH-USD": "#3B5BA9"}
CERTIFICATION = {
    "certified_by": "LedgerFlow data platform",
    "details": "Loaded from a published snapshot and compared with Trino before the views switch",
}
# name, label, SQL, number format, description
METRICS = [
    ("trades", "Trades", "sum(trade_count)", ",d", "Coinbase matches."),
    ("notional_usd", "Traded value (USD)", "sum(notional)", "SMART_NUMBER", "Sum of price times size."),
    ("vwap", "Average price (VWAP)", "sum(notional) / nullIf(sum(volume), 0)", "$,.2f",
     "Traded value / traded size, so large trades count more."),
    ("close_price", "Last price", "argMax(close, bar_minute)", "$,.2f", "Price of the last trade in the period."),
    ("range_pct", "High to low %", "100 * (max(high) - min(low)) / nullIf(min(low), 0)", ".2f",
     "Distance between the highest and lowest price of the period."),
    ("buyer_share_pct", "Buyer-driven share %", "100 * sum(buy_volume) / nullIf(sum(volume), 0)", ".1f",
     "Share of traded size where the buyer accepted the seller's price. 50 is balanced."),
    ("minutes", "Minutes with trades", "count()", ",d", "One minute bars that hold at least one trade."),
]
# One row per product and whole hour. The first and the last captured hour of a product are cut, so they are left out.
HOURS_TABLE = "crypto_hours"
HOURS_TIME = "hour_start"
HOURS_SQL = """SELECT product_id, hour_start, toHour(hour_start) AS hour_of_day, value_usd, minutes_with_trades
FROM (
    SELECT product_id, toStartOfHour(bar_minute) AS hour_start, sum(notional) AS value_usd, count() AS minutes_with_trades,
           min(hour_start) OVER (PARTITION BY product_id) AS first_hour, max(hour_start) OVER (PARTITION BY product_id) AS last_hour
    FROM serving.bars_1m
    GROUP BY product_id, hour_start
)
WHERE hour_start > first_hour AND hour_start < last_hour"""
HOUR_METRICS = [
    ("typical_hour_usd", "Typical hour (USD)", "quantileExact(0.5)(value_usd)", ",.0f", "Half of the hours traded more, half less."),
    ("quiet_hour_usd", "Quiet hour (USD)", "quantileExact(0.1)(value_usd)", ",.0f", "One hour in ten traded less than this."),
    ("sale_5pct_usd", "5% of a quiet hour (USD)", "0.05 * quantileExact(0.1)(value_usd)", ",.0f",
     "Selling this much in one quiet hour would be a twentieth of the trading."),
    ("hours", "Whole hours counted", "count()", ",d", "Hours between the first and the last captured hour."),
    ("minutes_without", "Minutes without a trade", "sum(60 - minutes_with_trades)", ",d", "Within the counted hours."),
    ("first_hour_utc", "From (UTC)", "formatDateTime(min(hour_start), '%Y-%m-%d %H:%i')", "", "First whole hour."),
    ("last_hour_utc", "To (UTC)", "formatDateTime(max(hour_start) + INTERVAL 1 HOUR, '%Y-%m-%d %H:%i')", "", "End of the last whole hour."),
]
DESCRIPTION_MD = """## Crypto Market Intraday

Coinbase trades of BTC-USD and ETH-USD in one minute bars, read from **ClickHouse**. This is a copy for fast dashboards: it is
loaded from a published Iceberg snapshot and compared with Trino before these views show it. Rebuild it to see newer trades.

**Reading it.** Times are UTC. *Average price* is weighted by size. *Buyer-driven share* above 50% means that more size was
traded by buyers accepting the asking price than by sellers accepting the bid; it describes the past and predicts nothing.
Only the captured days exist, and a period without a capture has no bars: it is missing, not zero. The table below shows the period.
Price axes do not start at zero, so moves look larger than they are.

**Planning a sale.** In a *typical hour* half of the hours traded more and half less. In a *quiet hour* only one hour in ten traded less.
*5% of a quiet hour* is a yardstick for size, not a limit: it covers Coinbase only and says nothing about the price
you will get. The hours of the day rest on about one week, a holiday week, so use them as a first impression and not as a rule."""


def connection() -> tuple[str, dict[str, str]]:
    """HTTP address and login headers of the ClickHouse behind CLICKHOUSE_URI."""
    u = urlparse(CLICKHOUSE_URI)
    headers = {"X-ClickHouse-User": unquote(u.username or ""), "X-ClickHouse-Key": unquote(u.password or "")}
    return f"http://{u.hostname}:{u.port}/", headers


def ask(sql: str) -> list[str]:
    url, headers = connection()
    with urllib.request.urlopen(urllib.request.Request(url, data=sql.encode(), headers=headers), timeout=30) as r:
        return r.read().decode().rstrip("\n").split("\t")


def is_running() -> bool:
    try:
        url, _ = connection()
        with urllib.request.urlopen(url + "ping", timeout=5) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


def provision_database(api: Api) -> int:
    body = {"database_name": DB_NAME, "sqlalchemy_uri": CLICKHOUSE_URI, "expose_in_sqllab": True,
            "allow_dml": False, "allow_ctas": False, "allow_cvas": False}
    existing = api.find("database", "database_name", DB_NAME)
    if existing:
        api.call("PUT", f"database/{existing['id']}", json=body)
        return existing["id"]
    return api.call("POST", "database/", json=body)["id"]


def provision_dataset(api: Api, db_id: int, table: str, time: str, metric_specs: list[tuple], text: str, sql: str | None = None) -> int:
    existing = api.find("dataset", "table_name", table, extra_filters=f",(col:schema,opr:eq,value:{SCHEMA})")
    query = {"sql": sql} if sql else {}
    if existing:
        ds_id = existing["id"]
    else:
        ds_id = api.call("POST", "dataset/", json={"database": db_id, "schema": SCHEMA, "table_name": table, **query})["id"]
    if sql:
        api.call("PUT", f"dataset/{ds_id}", json=query)
    api.call("PUT", f"dataset/{ds_id}", params={"override_columns": "true"}, json={})  # read the columns again
    ids = {m["metric_name"]: m["id"] for m in api.call("GET", f"dataset/{ds_id}")["result"]["metrics"]}
    extra = json.dumps({"certification": CERTIFICATION})
    metrics = [{"metric_name": name, "verbose_name": label, "expression": expression, "d3format": fmt or None, "description": note,
                "extra": extra, **({"id": ids[name]} if name in ids else {})}
               for name, label, expression, fmt, note in metric_specs]
    api.call("PUT", f"dataset/{ds_id}", json={
        "description": text, "extra": extra, "metrics": metrics, "main_dttm_col": time})
    return ds_id


def any_time(column: str = TIME) -> dict:
    """An open time filter, which the dashboard's time range control fills in."""
    return {"expressionType": "SIMPLE", "subject": column, "operator": "TEMPORAL_RANGE", "comparator": "No filter",
            "clause": "WHERE"}


def big_number(metric: str, fmt: str, note: str) -> tuple[dict, list[dict]]:
    adhoc = [any_time()]
    form = {"viz_type": "big_number_total", "metric": metric, "adhoc_filters": adhoc, "header_font_size": 0.4,
            "subheader_font_size": 0.15, "subheader": note, "y_axis_format": fmt}
    return form, [_query(adhoc, [], [metric], row_limit=1)]


def over_time(metric: str, fmt: str, product: str | None = None, viz: str = "echarts_timeseries_line",
              grain: str = "PT1H", stack: bool = False) -> tuple[dict, list[dict]]:
    adhoc = [any_time()]
    if product:
        adhoc.append({"expressionType": "SIMPLE", "clause": "WHERE", "subject": "product_id", "operator": "==",
                      "comparator": product})
    form = {"viz_type": viz, "x_axis": TIME, "time_grain_sqla": grain, "metrics": [metric], "groupby": ["product_id"],
            "adhoc_filters": adhoc, "row_limit": 10000, "show_legend": not product, "legendOrientation": "top",
            "y_axis_format": fmt, "x_axis_time_format": "%d %b %H:%M", "tooltipTimeFormat": "%Y-%m-%d %H:%M",
            "rich_tooltip": True, "zoomable": True, "markerEnabled": False, "connectNulls": False,
            "truncateYAxis": viz.endswith("line"), "y_axis_bounds": [None, None], "seriesType": "line"}
    if stack:
        form["stack"] = "Stack"
    x = {"columnType": "BASE_AXIS", "sqlExpression": TIME, "label": TIME, "expressionType": "SQL", "timeGrain": grain}
    return form, [_query(adhoc, [x, "product_id"], [metric], grain=grain)]


def busiest_minutes() -> tuple[dict, list[dict]]:
    adhoc, groupby = [any_time()], [TIME, "product_id"]
    metrics = ["notional_usd", "trades", "vwap", "range_pct", "buyer_share_pct"]
    form = {"viz_type": "table", "query_mode": "aggregate", "groupby": groupby, "metrics": metrics, "all_columns": [],
            "adhoc_filters": adhoc, "row_limit": 50, "order_desc": True, "timeseries_limit_metric": "notional_usd",
            "table_timestamp_format": "%Y-%m-%d %H:%M", "show_cell_bars": False, "percent_metrics": [],
            "server_pagination": False}
    return form, [_query(adhoc, groupby, metrics, orderby=[["notional_usd", False]], row_limit=50)]


def by_hour_of_day(product: str) -> tuple[dict, list[dict]]:
    adhoc = [any_time(HOURS_TIME), {"expressionType": "SIMPLE", "clause": "WHERE", "subject": "product_id", "operator": "==",
                                    "comparator": product}]
    metric, axis = "typical_hour_usd", "hour_of_day"
    form = {"viz_type": "echarts_timeseries_bar", "x_axis": axis, "metrics": [metric], "groupby": ["product_id"], "adhoc_filters": adhoc,
            "row_limit": 100, "show_legend": False, "y_axis_format": "SMART_NUMBER", "rich_tooltip": True, "orientation": "vertical",
            "xAxisForceCategorical": True, "x_axis_sort_asc": True, "x_axis_sort_series": "name", "x_axis_sort_series_ascending": True,
            "truncateYAxis": False, "y_axis_bounds": [None, None], "x_axis_title": "Hour of the day, UTC", "x_axis_title_margin": 25}
    x = {"columnType": "BASE_AXIS", "sqlExpression": axis, "label": axis, "expressionType": "SQL"}
    return form, [_query(adhoc, [x, "product_id"], [metric], orderby=[[axis, True]], row_limit=100)]


def sale_size() -> tuple[dict, list[dict]]:
    adhoc, groupby = [any_time(HOURS_TIME)], ["product_id"]
    metrics = ["sale_5pct_usd", "quiet_hour_usd", "typical_hour_usd", "first_hour_utc", "last_hour_utc", "hours", "minutes_without"]
    form = {"viz_type": "table", "query_mode": "aggregate", "groupby": groupby, "metrics": metrics, "all_columns": [],
            "adhoc_filters": adhoc, "row_limit": 100, "order_desc": True, "timeseries_limit_metric": "typical_hour_usd",
            "show_cell_bars": False, "percent_metrics": [], "server_pagination": False}
    return form, [_query(adhoc, groupby, metrics, orderby=[["typical_hour_usd", False]], row_limit=100)]


HOUR_CHARTS = {
    "size": ("How large is a sale? Quiet and typical hours", sale_size()),
    "btc_day": ("BTC-USD: typical hour by time of day (USD, UTC)", by_hour_of_day("BTC-USD")),
    "eth_day": ("ETH-USD: typical hour by time of day (USD, UTC)", by_hour_of_day("ETH-USD")),
}
CHARTS = {
    "trades": ("Crypto: trades", big_number("trades", ",d", "in the selected period")),
    "value": ("Crypto: traded value (USD)", big_number("notional_usd", "SMART_NUMBER", "price times size, B = billion")),
    "buyers": ("Crypto: buyer-driven share %", big_number("buyer_share_pct", ".1f", "50 is balanced")),
    "btc": ("BTC-USD average price per hour", over_time("vwap", "$,.0f", "BTC-USD")),
    "eth": ("ETH-USD average price per hour", over_time("vwap", "$,.0f", "ETH-USD")),
    "value_ts": ("Traded value per hour (USD)",
                 over_time("notional_usd", "SMART_NUMBER", viz="echarts_timeseries_bar", stack=True)),
    "buyers_ts": ("Buyer-driven share % per hour", over_time("buyer_share_pct", ".0f")),
    "busiest": ("The 50 busiest minutes by traded value", busiest_minutes()),
}
ROWS = [[("md", 12, 38)], [("trades", 4, 18), ("value", 4, 18), ("buyers", 4, 18)], [("size", 12, 22)],
        [("btc_day", 6, 40), ("eth_day", 6, 40)], [("btc", 6, 44), ("eth", 6, 44)],
        [("value_ts", 6, 44), ("buyers_ts", 6, 44)], [("busiest", 12, 50)]]


def layout(chart_ids: dict[str, int]) -> dict:
    out: dict = {"DASHBOARD_VERSION_KEY": "v2",
                 "ROOT_ID": {"type": "ROOT", "id": "ROOT_ID", "children": ["GRID_ID"]},
                 "GRID_ID": {"type": "GRID", "id": "GRID_ID", "children": [], "parents": ["ROOT_ID"]},
                 "HEADER_ID": {"id": "HEADER_ID", "type": "HEADER", "meta": {"text": TITLE}}}
    for number, row in enumerate(ROWS, start=1):
        row_id = f"ROW-{number}"
        out["GRID_ID"]["children"].append(row_id)
        out[row_id] = {"type": "ROW", "id": row_id, "children": [], "parents": ["ROOT_ID", "GRID_ID"],
                       "meta": {"background": "BACKGROUND_TRANSPARENT"}}
        for key, width, height in row:
            kind = "MARKDOWN" if key == "md" else "CHART"
            meta = {"code": DESCRIPTION_MD} if key == "md" else {"chartId": chart_ids[key], "sliceName": (CHARTS | HOUR_CHARTS)[key][0]}
            item = f"{kind}-{key}"
            out[item] = {"type": kind, "id": item, "children": [], "parents": ["ROOT_ID", "GRID_ID", row_id],
                         "meta": {"width": width, "height": height, **meta}}
            out[row_id]["children"].append(item)
    return out


def native_filters(ds_id: int) -> list[dict]:
    base = {"cascadeParentIds": [], "type": "NATIVE_FILTER", "description": "",
            "scope": {"rootPath": ["ROOT_ID"], "excluded": []},
            "defaultDataMask": {"extraFormData": {}, "filterState": {}, "ownState": {}}}
    return [
        {**base, "id": "NATIVE_FILTER-crypto-time", "name": "Time range (UTC)", "filterType": "filter_time",
         "targets": [{}], "controlValues": {"enableEmptyFilter": False}},
        {**base, "id": "NATIVE_FILTER-crypto-product", "name": "Product", "filterType": "filter_select",
         "targets": [{"datasetId": ds_id, "column": {"name": "product_id"}}],
         "controlValues": {"multiSelect": True, "enableEmptyFilter": False, "defaultToFirstItem": False,
                           "inverseSelection": False, "searchAllOptions": False, "sortAscending": True}},
    ]


def provision(api: Api) -> None:
    db_id = provision_database(api)
    ds_id = provision_dataset(api, db_id, TABLE, TIME, METRICS,
                              "One minute price bars per product, computed by ClickHouse from the published trades.")
    hours_id = provision_dataset(api, db_id, HOURS_TABLE, HOURS_TIME, HOUR_METRICS,
                                 "Traded value per product and whole hour, from the one minute bars.", HOURS_SQL)
    existing = api.find("dashboard", "slug", SLUG)
    dash_id = existing["id"] if existing else api.call(
        "POST", "dashboard/", json={"dashboard_title": TITLE, "slug": SLUG, "published": True})["id"]
    chart_ids = {key: upsert_chart(api, name, source, built, dash_id)
                 for source, group in ((ds_id, CHARTS), (hours_id, HOUR_CHARTS)) for key, (name, built) in group.items()}
    metadata = {"native_filter_configuration": native_filters(ds_id), "refresh_frequency": 0, "color_scheme": "supersetColors",
                "label_colors": COLORS, "expanded_slices": {}, "timed_refresh_immune_slices": [], "default_filters": "{}",
                "chart_configuration": {}}
    api.call("PUT", f"dashboard/{dash_id}", json={
        "dashboard_title": TITLE, "slug": SLUG, "published": True, "position_json": json.dumps(layout(chart_ids)),
        "json_metadata": json.dumps(metadata)})
    print(f"dashboard {BASE}/superset/dashboard/{SLUG}/ with {len(chart_ids)} charts")


def check(api: Api) -> int:
    dash = api.find("dashboard", "slug", SLUG)
    if dash is None:
        print(f"dashboard {SLUG}: MISSING")
        return 1
    failed, shown = 0, {}
    charts = {c["slice_name"]: c["id"] for c in api.call("GET", f"dashboard/{dash['id']}/charts")["result"]}
    for name, _ in (CHARTS | HOUR_CHARTS).values():
        if name not in charts:
            failed += 1
            print(f"FAIL {name}: not on the dashboard")
            continue
        result = api.call("GET", f"chart/{charts[name]}/data/", params={"force": "true"})["result"]
        rows = [row for q in result for row in q["data"]]
        error = next((q["error"] for q in result if q.get("error")), None)
        ok = bool(rows) and not error
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name}: {len(rows)} rows {error or ''}")
        if len(rows) == 1:
            shown[name] = float(next(iter(rows[0].values())))
    direct = ask(f"SELECT count(), toFloat64(sum(notional)), 100 * toFloat64(sumIf(size, taker_side = 'buy')) / toFloat64(sum(size)) FROM {SCHEMA}.trades")
    for key, want in zip(("trades", "value", "buyers"), map(float, direct), strict=True):
        got = shown.get(CHARTS[key][0])
        ok = got is not None and abs(got - want) <= 1e-6 * abs(want)
        failed += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {CHARTS[key][0]}: dashboard {got}, trades in ClickHouse {want}")
    return 1 if failed else 0


def main() -> int:
    checking = "--check" in sys.argv[1:]
    if not CLICKHOUSE_URI or not is_running():
        print("ClickHouse is not running; the crypto dashboard is not provisioned (start the compose profile `serve`)")
        return 1 if checking else 0
    api = Api()
    api.login()
    if checking:
        return check(api)
    provision(api)
    return 0


if __name__ == "__main__":
    sys.exit(main())
