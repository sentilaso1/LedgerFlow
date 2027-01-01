"""Write the two starter notebooks: `python docs/open-data/make_notebooks.py`. Run them with nbconvert."""

from pathlib import Path

import nbformat as nbf

HERE = Path(__file__).parent
FIND = '''from pathlib import Path

IMPORTS


def find(name):
    """The file on Kaggle, or next to this notebook, or where the build writes it."""
    for folder in (Path("/kaggle/input"), Path("."), Path("../../data/open")):
        for path in sorted(folder.rglob(name)):
            return path
    raise FileNotFoundError(name)
'''


def write(name, cells):
    book = nbf.v4.new_notebook(metadata={"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"}, "language_info": {"name": "python"}})
    for number, (kind, text) in enumerate(cells):
        cell = nbf.v4.new_markdown_cell(text) if kind == "md" else nbf.v4.new_code_cell(text)
        cell["id"] = f"cell-{number}"
        book.cells.append(cell)
    nbf.write(book, HERE / name)


write("bank_failures_starter.ipynb", [
    ("md", "# Which banks fail within a year?\n\nA first model in a few minutes, and the two mistakes that are easiest to make with this data."),
    ("code", FIND.replace("IMPORTS", "import matplotlib.pyplot as plt\nimport numpy as np\nimport pandas as pd") + '\nbanks = pd.read_parquet(find("bank_quarters.parquet"))\nbanks.groupby("split").agg(rows=("cert", "size"), banks=("cert", "nunique"), first=("as_of_date", "min"), last=("as_of_date", "max"))'),
    ("md", "## Mistake 1: using the outcome as a feature\n\n`failure_date` and `assisted_within_12m` are only known later. `cert` is a name, not a measurement. Leave all three out, with the dates.\n\nRows in the split `unlabelled` have no label yet: it is empty, not `False`. `embargo` is left out because training outcomes reach into 2006."),
    ("code", 'not_features = ["cert", "as_of_date", "report_date", "split", "state", "bank_class", "has_balance_gap",\n                "outcome_known", "failed_within_12m", "failure_date", "assisted_within_12m"]\nfeatures = [c for c in banks.columns if c not in not_features]\nparts = {s: banks[banks["split"] == s] for s in ("train", "test", "oot")}\nlabel = {s: p["failed_within_12m"].astype(bool) for s, p in parts.items()}\npd.DataFrame({"rows": {s: len(p) for s, p in parts.items()}, "failed": {s: int(y.sum()) for s, y in label.items()},\n              "share %": {s: round(100 * y.mean(), 3) for s, y in label.items()}})'),
    ("md", "Failures are rare, so accuracy says nothing: \"no bank ever fails\" is right more than 99% of the time. Average precision and the number of failures found in a short list say more."),
    ("code", 'from sklearn.ensemble import HistGradientBoostingClassifier\nfrom sklearn.metrics import average_precision_score, roc_auc_score\n\nmodel = HistGradientBoostingClassifier(max_iter=150, learning_rate=0.08, max_leaf_nodes=15, min_samples_leaf=50,\n                                       l2_regularization=1.0, early_stopping=False, random_state=0)\nmodel.fit(parts["train"][features], label["train"])\nscore = {s: model.predict_proba(parts[s][features])[:, 1] for s in ("test", "oot")}\nlow_equity = {s: -parts[s]["equity_to_assets_pct"].fillna(parts[s]["equity_to_assets_pct"].median()) for s in score}\n\nrows = []\nfor s in score:\n    for name, value in (("model", score[s]), ("lowest equity first", low_equity[s])):\n        rows.append((s, name, roc_auc_score(label[s], value), average_precision_score(label[s], value)))\npd.DataFrame(rows, columns=["split", "ranking", "ROC AUC", "average precision"]).round(3)'),
    ("md", "## A question someone could really ask\n\nIn each quarter you can read the reports of 50 banks. How many of the banks that failed in the next year were among them?"),
    ("code", 'def found(part, value, places=50):\n    frame = part[["cert", "as_of_date"]].assign(value=np.asarray(value), failed=part["failed_within_12m"].astype(bool))\n    frame["place"] = frame.groupby("as_of_date")["value"].rank(ascending=False, method="first")\n    failed = frame[frame["failed"]]\n    return failed.loc[failed["place"] <= places, "cert"].nunique(), failed["cert"].nunique()\n\nrows = []\nfor s in score:\n    for name, value in (("model", score[s]), ("lowest equity first", low_equity[s])):\n        rows.append((s, name, *found(parts[s], value)))\npd.DataFrame(rows, columns=["split", "ranking", "failed banks found", "failed banks"])'),
    ("md", "## Mistake 2: shuffling the rows\n\nA random split puts the same bank and the same crisis on both sides. Look at when failures happen: one wave makes up most of them, so a split by time is the only honest one."),
    ("code", 'failures = pd.read_csv(find("bank_failures.csv"), parse_dates=["failure_date"])\nper_year = failures[failures["type"] == "FAILURE"].groupby(failures["failure_date"].dt.year).size().reindex(range(1934, failures["failure_date"].dt.year.max() + 1), fill_value=0)\nax = per_year.plot(kind="bar", figsize=(11, 3.2), width=0.8, color="#257de0")\nax.set_xticks(range(0, len(per_year), 10), per_year.index[::10], rotation=0)\nax.set(title="US bank failures per year", xlabel="")\nax.spines[["top", "right"]].set_visible(False)\nplt.show()'),
    ("md", "## Ideas\n\n- Retrain every year with the data known by then, instead of once on the years before 2006.\n- Predict who fails among banks with *healthy* equity. That is where the surprises are; Silicon Valley Bank was one.\n- Fit survival models: the failure date is given.\n- Estimate the loss to the insurance fund from `bank_failures.csv`."),
])

write("company_fundamentals_starter.ipynb", [
    ("md", "# What did people know on that day?\n\nMost free fundamentals show each figure as it stands today, after corrections. A backtest on them uses numbers nobody had. This data keeps every version."),
    ("code", FIND.replace("IMPORTS", "import pandas as pd") + '\nknown = pd.read_parquet(find("fundamentals_as_known.parquet"))\nversions = pd.read_parquet(find("annual_figure_versions.parquet"))\ncompanies = pd.read_csv(find("companies.csv"), dtype={"cik": str, "sic": str, "fiscal_year_end": str})\nversions = versions[~versions["scale_doubtful"]]  # some companies tag a figure 1,000 times too large or small\nprint(f"{len(known):,} company months, {len(versions):,} versions of annual figures, {len(companies):,} companies")'),
    ("md", "## One company\n\nGeneral Electric first reported a loss of 5.8 billion dollars for 2017. A year later the same loss was 8.5 billion, as its next annual report shows."),
    ("code", 'ge = versions[(versions["cik"] == "0000040545") & (versions["concept"] == "NetIncomeLoss") & (versions["period_end"] == "2017-12-31")]\nge[["version_no", "value", "known_from", "known_to", "form", "accession_number"]]'),
    ("code", 'rows = known[(known["cik"] == "0000040545") & (known["fy_period_end"] == "2017-12-31")]\nrows[["as_of_date", "net_income_fy", "latest_filed"]].iloc[[0, -1]]'),
    ("md", "The monthly table never shows the second number before it was filed.\n\n## How often does this happen?"),
    ("code", 'key = ["cik", "concept", "unit", "period_start", "period_end"]\nfirst = versions[versions["version_no"] == 1].set_index(key)\nlast = versions[versions["known_to"].isna()].set_index(key)\nboth = first[["metric", "value", "known_from"]].join(last[["value"]], suffixes=("", "_today"))\nboth["changed"] = both["value"] != both["value_today"]\nmain = ["revenue", "net_income", "operating_income", "operating_cash_flow", "eps_diluted", "capex"]\ntable = both[both["metric"].isin(main)].groupby("metric")["changed"].agg(figures="size", changed="sum", share="mean")\ntable["share"] = (100 * table["share"]).round(1).astype(str) + " %"\ntable.sort_values("changed", ascending=False)'),
    ("md", "A change is not always a mistake. Companies also change earlier years when they sell a business or when accounting rules change.\n\n## What a backtest with today's figures gets wrong\n\nFor each fiscal year we compare the revenue growth known three months after the year ended with the growth that today's figures give."),
    ("code", '''revenue = versions[versions["metric"] == "revenue"]


def standing(day):
    "The version of each figure that was public on a day; `day` is one date per row."
    return revenue[(revenue["known_from"] < day) & (revenue["known_to"].isna() | (revenue["known_to"] >= day))]


def growth(this_year, year_before):
    "Growth per company, concept and year end, from two sets of versions."
    key = ["cik", "concept", "period_end"]
    now = this_year.drop_duplicates(key)[[*key, "period_start", "value"]]
    before = year_before.drop_duplicates(key)[[*key, "value"]]
    now = now.assign(ended=now["period_start"] - pd.Timedelta(days=1))
    pair = now.merge(before, left_on=["cik", "concept", "ended"], right_on=key, suffixes=("", "_before"))
    pair = pair[pair["value_before"] > 1e6]
    return pair.set_index(key)["value"].div(pair.set_index(key)["value_before"]).sub(1).mul(100)


# 92 days after the year ended, for the year itself and for the year before it
then = growth(standing(revenue["period_end"] + pd.Timedelta(days=92)), standing(revenue["period_end"] + pd.Timedelta(days=92 + 365)))
current = revenue[revenue["known_to"].isna()]
today = growth(current, current)

both = pd.concat({"then": then, "today": today}, axis=1).dropna()
gap = (both["today"] - both["then"]).abs()
pd.Series({"company years": len(both), "growth differs by more than 0.1 point, %": round(100 * (gap > 0.1).mean(), 1),
           "by more than 1 point, %": round(100 * (gap > 1).mean(), 1),
           "by more than 5 points, %": round(100 * (gap > 5).mean(), 1)}).to_frame("result")'''),
    ("md", "## Using the monthly table\n\nFilter `has_implausible_value` first: some companies tag figures in the wrong scale, and nothing was corrected for you. Industry comes from `companies.csv` and is today's industry."),
    ("code", 'clean = known[~known["has_implausible_value"]].merge(companies[["cik", "name", "sic_division"]], on="cik")\nmonth = clean[clean["as_of_date"] == clean["as_of_date"].max()]\nmonth.groupby("sic_division").agg(companies=("cik", "size"), median_margin=("net_margin_pct", "median"), median_growth=("revenue_growth_yoy_pct", "median")).round(1).sort_values("companies", ascending=False)'),
    ("md", "## Ideas\n\n- Join prices by ticker and month, and measure how much a strategy loses when it may only use `fundamentals_as_known.parquet`.\n- Predict which figures will be changed later.\n- Companies that left the market stay in the table, so the figures have no survivorship bias; they drop out two years after their last report. Prices of such companies are harder to find."),
])
