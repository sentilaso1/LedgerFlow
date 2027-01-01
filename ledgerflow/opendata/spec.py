"""What is published: every file, its columns and their meaning. The data dictionaries are made from this."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Column:
    source: str
    name: str
    description: str


@dataclass(frozen=True)
class File:
    name: str
    table: str
    description: str
    key: tuple[str, ...]
    columns: tuple[Column, ...]

    def source_of(self, name: str) -> str:
        return next(column.source for column in self.columns if column.name == name)


@dataclass(frozen=True)
class Dataset:
    slug: str
    title: str
    subtitle: str
    tags: tuple[str, ...]
    notebook: str
    files: tuple[File, ...]


def _same(name: str, description: str) -> Column:
    return Column(name, name, description)


BANK_QUARTERS = File(
    "bank_quarters.parquet",
    "ds.bank_failure_features",
    "One row per US bank and quarterly report since 1984, with 20 measures of its health and whether it failed in the following year.",
    ("cert", "as_of_date"),
    (
        _same("cert", "FDIC certificate number of the bank. Use it to group the rows of one bank; never use it as a feature."),
        _same("as_of_date", "Day the prediction is made: report date plus 90 days, when the report is surely public."),
        Column("feature_report_date", "report_date", "Last day of the quarter the figures describe."),
        _same("split", "train (before 2006), embargo (2006, leave out), test (2007 to 2013), oot (2014 onward, out of time), unlabelled (outcome not known yet)."),
        Column("stalp", "state", "State, as in this report."),
        Column("bkclass", "bank_class", "FDIC charter class, as in this report. N: national bank. SM and NM: state bank, member or not of the Federal Reserve. SB, SL, SI: savings institutions. OI: US branch of a foreign bank. NC: see FDIC."),
        Column("log10_asset", "log10_assets", "Base 10 logarithm of total assets in thousands of USD: 6 is one billion dollars."),
        _same("asset_growth_1y_pct", "Growth of total assets in one year, percent. Empty without the report of exactly one year earlier."),
        _same("equity_to_assets_pct", "Equity over total assets, percent."),
        Column("rbc1aaj", "tier1_leverage_pct", "Tier 1 leverage ratio, percent. Empty where the bank did not report it, often before 1990."),
        Column("rbcrwaj", "total_risk_based_capital_pct", "Total risk-based capital ratio, percent. Empty where the bank did not report it: always before 1990, and for many small banks since 2020."),
        _same("noncurrent_assets_to_assets_pct", "Loans 90 days late or not accruing plus foreclosed property, over total assets, percent."),
        _same("noncurrent_loans_to_loans_pct", "The same bad assets over net loans, percent. Includes foreclosed property, so it overstates a pure loan ratio."),
        Column("ntlnlsr", "net_charge_offs_to_loans_pct", "Net charge-offs over loans, year to date, percent."),
        Column("ore_to_assets_pct", "foreclosed_property_to_assets_pct", "Foreclosed property over total assets, percent."),
        Column("p3asset_to_assets_pct", "past_due_30_89_to_assets_pct", "Assets 30 to 89 days late over total assets, percent. Empty until 2000."),
        Column("roa", "roa_pct", "Return on assets, year to date, annualised, percent."),
        Column("roe", "roe_pct", "Return on equity, year to date, annualised, percent."),
        Column("roa_change_1y", "roa_change_1y_pp", "Return on assets minus that of one year earlier, percentage points."),
        Column("nimy", "net_interest_margin_pct", "Net interest margin, percent."),
        _same("efficiency_ratio_pct", "Costs over income, year to date, percent. Lower is better."),
        _same("net_loans_to_deposits_pct", "Net loans over deposits, percent."),
        Column("coredep_to_assets_pct", "core_deposits_to_assets_pct", "Core deposits over total assets, percent."),
        _same("uninsured_deposits_pct", "Uninsured deposits over deposits, percent."),
        _same("securities_to_assets_pct", "Securities over total assets, percent."),
        _same("cash_to_assets_pct", "Cash and balances due from banks over total assets, percent."),
        _same("has_balance_gap", "True when assets differ from liabilities plus equity by more than 10 thousand USD in the report itself."),
        Column("label_complete", "outcome_known", "True when the 365 days after as_of_date are over."),
        _same("failed_within_12m", "LABEL. True when the bank failed in the 365 days after as_of_date. Empty while outcome_known is false."),
        Column("label_faildate", "failure_date", "OUTCOME, not a feature. Day of that failure."),
        _same("assisted_within_12m", "OUTCOME, not a feature. True when the FDIC gave open-bank assistance in the same window. Not counted as a failure."),
    ),
)

BANK_FAILURES = File(
    "bank_failures.csv",
    "marts.fct_bank_failure",
    "Every failure and assistance transaction on the FDIC list since 1934.",
    ("failure_date", "name", "city", "type"),
    (
        _same("cert", "FDIC certificate number. Empty for 488 old entries, which cannot be linked to reports."),
        _same("name", "Name of the bank."),
        _same("city", "City."),
        Column("pstalp", "state", "State."),
        Column("faildate", "failure_date", "Day of the failure or assistance."),
        Column("restype", "type", "FAILURE, or ASSISTANCE when the bank stayed open with help."),
        Column("qbfasset", "assets_usd_thousands", "Total assets in the last report before, thousands of USD."),
        Column("qbfdep", "deposits_usd_thousands", "Total deposits in the last report before, thousands of USD."),
        Column("cost", "estimated_loss_usd_thousands", "Estimated loss of the deposit insurance fund, thousands of USD. The FDIC revises it for years."),
        Column("bidname", "acquirer", "Bank that took over the deposits. Empty where there was none or the FDIC gives none."),
    ),
)

FUNDAMENTALS = File(
    "fundamentals_as_known.parquet",
    "ds.company_fundamentals_pit",
    "One row per company and month end since June 2009, with the figures as they were known on that day.",
    ("cik", "as_of_date"),
    (
        _same("cik", "SEC company number, 10 digits, as text."),
        _same("as_of_date", "Month end. Every figure in the row was filed before this day."),
        _same("fy_period_end", "Last day of the latest fiscal year known on that day."),
        _same("revenue_fy", "Revenue of that fiscal year, USD."),
        _same("net_income_fy", "Net income of that fiscal year, USD."),
        _same("operating_income_fy", "Operating income of that fiscal year, USD."),
        _same("operating_cash_flow_fy", "Cash from operating activities in that fiscal year, USD."),
        _same("eps_diluted_fy", "Diluted earnings per share of that fiscal year, USD. In the shares of that day: a later split changes the figure once the company files it again."),
        _same("balance_sheet_date", "Date of the latest balance sheet known on that day."),
        _same("total_assets", "Total assets, USD."),
        _same("total_liabilities", "Total liabilities, USD. Empty when the company reports no total."),
        _same("total_equity", "Equity of the shareholders, USD."),
        _same("cash", "Cash and cash equivalents, USD."),
        _same("net_margin_pct", "Net income over revenue, percent."),
        _same("roa_pct", "Net income over total assets at the end of the fiscal year, percent."),
        _same("liabilities_to_assets_pct", "Total liabilities over total assets, percent."),
        _same("revenue_growth_yoy_pct", "Revenue growth against the year before, both as known on that day, percent."),
        _same("latest_filed", "Latest filing date among the figures in the row."),
        _same("days_since_latest_filing", "Days from latest_filed to as_of_date."),
        _same("has_implausible_value", "True when a figure is an evident tagging error of the company, for example a wrong scale, negative assets, or more cash than assets. Values are not changed; filter on this first."),
    ),
)

ANNUAL_VERSIONS = File(
    "annual_figure_versions.parquet",
    "marts.fct_financial_fact",
    "Every version of every annual figure: the value first filed, each later correction, and the days between which it was the known one.",
    ("cik", "concept", "unit", "period_start", "period_end", "version_no"),
    (
        _same("cik", "SEC company number, 10 digits, as text."),
        _same("metric", "Plain name of the figure, for example revenue. Several concepts can map to one metric."),
        _same("concept", "US GAAP tag the company used."),
        _same("unit", "USD, USD/shares or shares."),
        _same("period_start", "First day of the year the figure describes (350 to 380 days)."),
        _same("period_end", "Last day of that year, as the company typed it. In 182 rows it is later than the filing."),
        _same("version_no", "1 for the value first filed, 2 for the first different value filed later, and so on."),
        _same("value", "The figure, in the unit of the row."),
        _same("known_from", "Day this value was first filed. It is public from the day after."),
        _same("known_to", "Day a different value was filed. Empty for the value that still stands."),
        Column("fact_version_sk", "scale_doubtful", "True when two versions of this figure are 500 times or more apart: one of them is most likely in the wrong scale. Filter on this first."),
        Column("first_form", "form", "Form that first carried the value, for example 10-K."),
        Column("first_accn", "accession_number", "SEC number of that filing, to look it up."),
    ),
)

COMPANIES = File(
    "companies.csv",
    "marts.dim_company",
    "Names and industries of the companies in the two other files, as they are today.",
    ("cik",),
    (
        _same("cik", "SEC company number, 10 digits. Read it as text or the leading zeros are lost."),
        _same("name", "Current name. Empty for one company that the SEC directory does not list."),
        Column("primary_ticker", "ticker", "Current main ticker. Empty for most companies that are no longer listed."),
        _same("sic", "Industry code today."),
        _same("sic_description", "Industry today."),
        _same("sic_division", "Industry division today. Not what it was in the past."),
        _same("fiscal_year_end", "Month and day on which the fiscal year ends (MMDD). Read it as text."),
        _same("state_of_incorporation", "State or country code of incorporation."),
    ),
)

DATASETS: dict[str, Dataset] = {
    "bank-failures": Dataset(
        "us-bank-failures-early-warning",
        "US Bank Failures: Early Warning, 1984-2026",
        "Every bank report since 1984, and whether the bank failed within a year",
        ("banking", "finance", "classification", "tabular", "time series analysis"),
        "bank_failures_starter.ipynb",
        (BANK_QUARTERS, BANK_FAILURES),
    ),
    "company-fundamentals": Dataset(
        "us-company-fundamentals-as-known",
        "US Company Fundamentals, As Known on Each Date",
        "No look-ahead: what each annual figure was before it was restated",
        ("finance", "business", "investing", "tabular", "time series analysis"),
        "company_fundamentals_starter.ipynb",
        (FUNDAMENTALS, ANNUAL_VERSIONS, COMPANIES),
    ),
}
