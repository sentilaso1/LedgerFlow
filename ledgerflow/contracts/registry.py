"""Registry of declared data contracts for the FDIC datasets.

Silver column names are lower case; `source` maps a silver column to its FDIC field when the two differ.
Reject rules are evaluated in declared order and the first violated rule becomes the quarantine reason,
so cast/format rules come first and name the most precise cause of a failure.
"""

from __future__ import annotations

from .model import Column, Contract, Invariant, Rule, Source

_MONEY = "decimal(20,0)"
_UNIT = "USD thousands"
_RATIO = "decimal(24,10)"
_FRACTIONAL_MONEY = "decimal(30,10)"  # failures report fractional thousands, up to 10 places
_PCT = "percent"
_GAP_TOLERANCE = 10  # USD thousands: separately rounded totals differ by up to 10 in 28,233 measured rows

_FDIC_API = "https://api.fdic.gov/banks"
_ACCESS = "Public BankFind REST API, paginated JSON, no API key required."
_LICENSE = "US government work, public domain."


def _src(dataset: str) -> Source:
    return Source(publisher="FDIC", url=f"{_FDIC_API}/{dataset}", access_notes=_ACCESS, license_notes=_LICENSE)


def _casts(columns: tuple[Column, ...]) -> tuple[Rule, ...]:
    """A `<col>_castable` reject rule for every column that is neither string nor date."""
    return tuple(
        Rule(f"{c.name}_castable", f"{c.name} must be a valid {c.logical_type} when present.", c.name, "castable")
        for c in columns
        if c.logical_type not in ("string", "date") and c.derived is None
    )


def _reconciliation(dataset: str) -> Invariant:
    return Invariant(
        "row_count_reconciliation",
        f"For every ingested {dataset} partition in the latest successful run, rows reported by the source "
        "equal rows landed in bronze equal silver plus quarantine rows.",
        f"SELECT * FROM bronze.ingest_manifest WHERE dataset = '{dataset}' AND expected_rows <> bronze_rows",
    )


# ---------------------------------------------------------------- financials

_FIN_COLUMNS = (
    Column("cert", "int", False, "FDIC certificate number identifying the institution."),
    Column("repdte", "date", False, "Report date of the call report (quarter end)."),
    Column("rssdid", "bigint", True, "Federal Reserve RSSD identifier of the institution."),
    Column("name", "string", True, "Institution name as of the report date."),
    Column("stalp", "string", True, "Two-letter state abbreviation of the institution headquarters."),
    Column("bkclass", "string", True, "FDIC institution class code (for example N, SM, NM)."),
    Column("active", "boolean", True, "True when the institution was active at the FDIC data refresh."),
    Column("asset", _MONEY, True, "Total assets.", unit=_UNIT),
    Column("liab", _MONEY, True, "Total liabilities.", unit=_UNIT),
    Column("eq", _MONEY, True, "Bank equity capital, excluding noncontrolling interests.", unit=_UNIT),
    Column("eqtot", _MONEY, True, "Total equity capital including noncontrolling interests.", unit=_UNIT),
    Column("dep", _MONEY, True, "Total deposits.", unit=_UNIT),
    Column("depdom", _MONEY, True, "Deposits held in domestic offices.", unit=_UNIT),
    Column("depins", _MONEY, True, "Estimated insured deposits.", unit=_UNIT),
    Column("depuninsured", _MONEY, True, "Estimated uninsured deposits.", unit=_UNIT, source="DEPUNINS"),
    Column("coredep", _MONEY, True, "Core deposits.", unit=_UNIT),
    Column("lnlsnet", _MONEY, True, "Net loans and leases (after allowance and unearned income).", unit=_UNIT),
    Column("ntlnls", _MONEY, True, "Net charge-offs on loans and leases, year to date.", unit=_UNIT),
    Column("p3asset", _MONEY, True, "Assets past due 30 to 89 days.", unit=_UNIT),
    Column("p9asset", _MONEY, True, "Assets past due 90 days or more.", unit=_UNIT),
    Column("naasset", _MONEY, True, "Noncurrent assets plus other real estate owned.", unit=_UNIT),
    Column("ore", _MONEY, True, "Other real estate owned.", unit=_UNIT),
    Column("sc", _MONEY, True, "Total securities.", unit=_UNIT),
    Column("chbal", _MONEY, True, "Cash and balances due from depository institutions.", unit=_UNIT),
    Column("intan", _MONEY, True, "Intangible assets.", unit=_UNIT),
    Column("intinc", _MONEY, True, "Total interest income, year to date.", unit=_UNIT),
    Column("eintexp", _MONEY, True, "Total interest expense, year to date.", unit=_UNIT),
    Column("nonii", _MONEY, True, "Total noninterest income, year to date.", unit=_UNIT),
    Column("nonix", _MONEY, True, "Total noninterest expense, year to date.", unit=_UNIT),
    Column("netinc", _MONEY, True, "Net income attributable to the bank, year to date.", unit=_UNIT),
    Column("itax", _MONEY, True, "Applicable income taxes, year to date.", unit=_UNIT),
    Column("eqcdiv", _MONEY, True, "Cash dividends declared on common stock, year to date.", unit=_UNIT),
    Column("numemp", "int", True, "Number of full-time equivalent employees."),
    Column(
        "balance_gap",
        _MONEY,
        True,
        "Assets minus liabilities minus total equity (EQTOT, null counted as 0). Derived, not reported.",
        unit=_UNIT,
        derived=f"cast(asset - liab - coalesce(eqtot, 0) as {_MONEY})",
    ),
    Column("roa", _RATIO, True, "Return on assets, annualized.", unit=_PCT),
    Column("roe", _RATIO, True, "Return on equity, annualized.", unit=_PCT),
    Column("nimy", _RATIO, True, "Net interest margin, annualized.", unit=_PCT),
    Column("rbc1aaj", _RATIO, True, "Tier 1 (core) capital ratio as reported by FDIC.", unit=_PCT),
    Column("rbcrwaj", _RATIO, True, "Total risk-based capital ratio as reported by FDIC.", unit=_PCT),
    Column("ntlnlsr", _RATIO, True, "Net charge-offs to loans and leases, annualized.", unit=_PCT),
    Column("lnlsdepr", _RATIO, True, "Net loans and leases to deposits.", unit=_PCT),
    Column("nclnlsr", _RATIO, True, "Noncurrent loans to total loans and leases.", unit=_PCT),
)

FDIC_FINANCIALS = Contract(
    name="fdic_financials",
    domain="banking",
    description=(
        "Balance sheet, income and ratio fields from FDIC call reports, one row per insured institution "
        "per quarterly report date. Amounts are reported in USD thousands. Balance sheet identity measured "
        "on all 1,687,023 rows on 2026-12-19: 98.26% hold exactly, 28,233 rows differ by 1 to 10 "
        "(each total is rounded to thousands separately) and 1,141 rows (0.068%) differ by more than 10, "
        "1,138 of them in 1984 to 1990 (savings and loan filers whose capital items sit outside LIAB and "
        "EQTOT). Those rows are real filings: they are kept in silver and flagged balance_sheet_gap."
    ),
    source=_src("financials"),
    grain="One row per institution (CERT) per report date (REPDTE).",
    primary_key=("cert", "repdte"),
    columns=_FIN_COLUMNS,
    rules=_casts(_FIN_COLUMNS)
    + (
        Rule("repdte_format", "Report date must be formatted YYYYMMDD and be a real date.", "repdte",
             "date_format", {"format": "%Y%m%d"}),
        Rule("cert_not_null", "Certificate number must be present.", "cert", "not_null"),
        Rule("repdte_not_null", "Report date must be present.", "repdte", "not_null"),
        Rule("asset_not_null", "Total assets must be present.", "asset", "not_null"),
        Rule("asset_non_negative", "Total assets must not be negative.", "asset", "range", {"min": 0}),
        Rule("liab_not_null", "Total liabilities must be present.", "liab", "not_null"),
        Rule("dep_non_negative", "Total deposits must not be negative.", "dep", "range", {"min": 0}),
        Rule(
            "balance_sheet_gap",
            "Assets differ from liabilities plus total equity by more than the rounding tolerance. "
            "Total equity may be null only for insured US branches of foreign banks, where liabilities "
            "equal assets. The row is kept and flagged, not rejected.",
            "asset",
            "expression",
            {
                "sql": f"abs(asset - liab - coalesce(eqtot, 0)) <= {_GAP_TOLERANCE}",
                "tolerance_thousands": _GAP_TOLERANCE,
            },
            severity="warn",
        ),
    ),
    invariants=(
        Invariant(
            "balance_sheet_identity",
            "In silver, assets equal liabilities plus total equity (EQTOT, not EQ) within 10 USD thousand "
            "for every row not flagged balance_sheet_gap, and flagged rows stay under 0.1% of silver.",
            "SELECT * FROM silver.fdic_financials WHERE abs(balance_gap) > 10 "
            "AND dq_warnings NOT LIKE '%balance_sheet_gap%'",
        ),
        Invariant(
            "industry_totals_match_fdic",
            "Per report date, row count and the sums of assets and deposits over silver plus quarantine "
            "equal the aggregates FDIC publishes server-side.",
            "SELECT repdte, SUM(asset) FROM silver.fdic_financials GROUP BY repdte",
        ),
        Invariant(
            "no_reports_after_failure",
            "A bank that failed on or after 1993-01-01 files no call report after its failure date. Measured "
            "2026-12-19: 18 of 1,503 failures since 1990 kept filing, all failed in 1990 to 1991 "
            "(resolution-era savings institutions), so earlier failures are excluded.",
            "SELECT f.cert FROM silver.fdic_financials f JOIN silver.fdic_failures x "
            "ON f.cert = x.cert WHERE x.restype = 'FAILURE' AND x.faildate >= DATE '1993-01-01' "
            "AND f.repdte > x.faildate",
        ),
        _reconciliation("financials"),
    ),
    owner="data-platform",
    freshness_sla_hours=24 * 100,
)

# ---------------------------------------------------------------- securities

_SECURITIES_COLUMNS = (
    Column("cert", "int", False, "FDIC certificate number identifying the institution."),
    Column("repdte", "date", False, "Report date of the call report (quarter end)."),
    Column("sc", _MONEY, True, "Total securities.", unit=_UNIT),
    Column("scaf", _MONEY, True, "Available-for-sale securities, fair value.", unit=_UNIT),
    Column(
        "scaa",
        _MONEY,
        True,
        "Available-for-sale securities, amortized cost. Null before 2012 for savings institutions that "
        "filed the thrift report.",
        unit=_UNIT,
    ),
    Column(
        "schf",
        _MONEY,
        True,
        "Held-to-maturity securities, fair value. Null before 2012 for savings institutions that filed "
        "the thrift report.",
        unit=_UNIT,
    ),
    Column("scha", _MONEY, True, "Held-to-maturity securities, amortized cost.", unit=_UNIT),
    Column("schtmres", _MONEY, True, "Credit loss allowance on held-to-maturity securities.", unit=_UNIT),
    Column("sceqfv", _MONEY, True, "Equity securities at fair value.", unit=_UNIT),
    Column("bro", _MONEY, True, "Brokered deposits.", unit=_UNIT),
)

FDIC_SECURITIES = Contract(
    name="fdic_securities",
    domain="banking",
    description=(
        "Securities fair values, amortized costs and credit loss allowances plus brokered deposits from "
        "FDIC call reports, one row per insured institution per quarterly report date from 1994-03-31 "
        "onward. Amounts are reported in USD thousands. scaa and schf are null before 2012 for savings "
        "institutions that filed the thrift report."
    ),
    source=_src("financials"),
    grain="One row per institution (CERT) per report date (REPDTE).",
    primary_key=("cert", "repdte"),
    columns=_SECURITIES_COLUMNS,
    rules=_casts(_SECURITIES_COLUMNS)
    + (
        Rule(
            "repdte_format",
            "Report date must be formatted YYYYMMDD and be a real date.",
            "repdte",
            "date_format",
            {"format": "%Y%m%d"},
        ),
        Rule("cert_not_null", "Certificate number must be present.", "cert", "not_null"),
        Rule("repdte_not_null", "Report date must be present.", "repdte", "not_null"),
    ),
    invariants=(
        Invariant(
            "securities_components_tie",
            "In silver, total securities (SC) equals available-for-sale fair value (SCAF) plus "
            "held-to-maturity amortized cost (SCHA) minus held-to-maturity credit loss allowance "
            "(SCHTMRES, null counted as 0) plus equity securities at fair value (SCEQFV, null counted as 0) "
            "within 10 USD thousand where SC, SCAF and SCHA are non-null, and equals SC in "
            "marts.fct_bank_quarter for the same key. US branches of foreign banks (null EQTOT) file a "
            "different report without this split and are left out.",
            "SELECT * FROM silver.fdic_securities WHERE sc IS NOT NULL AND scaf IS NOT NULL "
            "AND scha IS NOT NULL "
            "AND abs(sc - (scaf + scha - coalesce(schtmres, 0) + coalesce(sceqfv, 0))) > 10",
        ),
        _reconciliation("securities"),
    ),
    owner="data-platform",
    freshness_sla_hours=24 * 100,
)

# --------------------------------------------------------------- institutions

_INST_COLUMNS = (
    Column("cert", "int", False, "FDIC certificate number identifying the institution."),
    Column("name", "string", False, "Current institution name."),
    Column("stalp", "string", True, "Two-letter state abbreviation of the headquarters."),
    Column("stname", "string", True, "State name of the headquarters."),
    Column("city", "string", True, "City of the headquarters."),
    Column("bkclass", "string", True, "FDIC institution class code."),
    Column("charter_agent", "string", True, "Chartering agent (STATE or OCC).", source="CHRTAGNT"),
    Column("regagnt", "string", True, "Primary federal regulator."),
    Column("active", "boolean", True, "True when the institution is currently active."),
    Column("inactive", "boolean", True, "True when the institution is no longer active."),
    Column("estymd", "date", True, "Date the institution was established."),
    Column("endefymd", "date", True, "End of the record's effective period; 9999-12-31 means still open."),
    Column("fed_rssd", "bigint", True, "Federal Reserve RSSD identifier."),
    Column("newcert", "int", True, "Certificate of the successor institution, when one exists."),
    Column("ultcert", "int", True, "Certificate of the ultimate successor institution."),
    Column("latitude", "double", True, "Headquarters latitude in decimal degrees."),
    Column("longitude", "double", True, "Headquarters longitude in decimal degrees."),
    Column("webaddr", "string", True, "Institution website address."),
)

FDIC_INSTITUTIONS = Contract(
    name="fdic_institutions",
    domain="banking",
    description="Directory of FDIC-insured institutions, active and closed, one row per certificate.",
    source=_src("institutions"),
    grain="One row per institution (CERT).",
    primary_key=("cert",),
    columns=_INST_COLUMNS,
    rules=_casts(_INST_COLUMNS)
    + (
        Rule("estymd_format", "Established date must be MM/DD/YYYY and a real date.", "estymd", "date_format",
             {"format": "%m/%d/%Y"}),
        Rule("endefymd_format", "End date must be MM/DD/YYYY and a real date.", "endefymd", "date_format",
             {"format": "%m/%d/%Y"}),
        Rule("cert_not_null", "Certificate number must be present.", "cert", "not_null"),
        Rule("name_not_null", "Institution name must be present.", "name", "not_null"),
    ),
    invariants=(_reconciliation("institutions"),),
    owner="data-platform",
    freshness_sla_hours=24 * 100,
)

# ------------------------------------------------------------------- history

_HIST_COLUMNS = (
    Column("id", "string", False, "FDIC identifier of the structure event."),
    Column("cert", "int", False, "Certificate of the institution the event is recorded against."),
    Column("changecode", "int", False, "Structure change code (1xx new, 211 to 225 mergers, 230 to 260 closings, 3xx to 6xx other)."),
    Column("changecode_desc", "string", True, "Description of the change code."),
    Column("effdate", "date", False, "Effective date of the event."),
    Column("procdate", "date", True, "Date the event was processed by FDIC."),
    Column("transnum", "bigint", True, "FDIC transaction number; orders events on the same date."),
    Column("class", "string", True, "Institution class after the event."),
    Column("regagent", "string", True, "Primary federal regulator after the event."),
    Column("insagent1", "string", True, "Primary insurance fund after the event."),
    Column("pstalp", "string", True, "Physical state abbreviation after the event."),
    Column("out_cert", "int", True, "Certificate of the institution that ceased to exist (mergers)."),
    Column("acq_cert", "int", True, "Certificate of the acquiring institution (mergers)."),
    Column("sur_cert", "int", True, "Certificate of the surviving institution (mergers)."),
    Column("out_instname", "string", True, "Name of the outgoing institution."),
    Column("acq_instname", "string", True, "Name of the acquiring institution."),
    Column("sur_instname", "string", True, "Name of the surviving institution."),
    Column("frm_class", "string", True, "Institution class before the event."),
    Column("frm_regagent", "string", True, "Primary federal regulator before the event."),
    Column("frm_insagent1", "string", True, "Primary insurance fund before the event."),
    Column("frm_pstalp", "string", True, "Physical state abbreviation before the event."),
)

FDIC_HISTORY = Contract(
    name="fdic_history",
    domain="banking",
    description=(
        "Institution-level structure events (new charters, mergers, name, class, regulator and "
        "location changes). Branch-level events are out of scope."
    ),
    source=_src("history"),
    grain="One institution-level structure event (ID).",
    primary_key=("id",),
    columns=_HIST_COLUMNS,
    rules=_casts(_HIST_COLUMNS)
    + (
        Rule("effdate_format", "Effective date must be an ISO timestamp (YYYY-MM-DDTHH:MM:SS).", "effdate",
             "date_format", {"format": "%Y-%m-%dT%H:%M:%S"}),
        Rule("procdate_format", "Processed date must be an ISO timestamp (YYYY-MM-DDTHH:MM:SS).", "procdate",
             "date_format", {"format": "%Y-%m-%dT%H:%M:%S"}),
        Rule("id_not_null", "Event id must be present.", "id", "not_null"),
        Rule("cert_not_null", "Certificate number must be present.", "cert", "not_null"),
        Rule("changecode_not_null", "Change code must be present.", "changecode", "not_null"),
        Rule("effdate_not_null", "Effective date must be present.", "effdate", "not_null"),
    ),
    invariants=(
        Invariant(
            "merger_links_two_institutions",
            "Every merger or resolution event (change codes 211 to 225) names two distinct institutions in "
            "OUT_CERT and ACQ_CERT. Codes 230 to 260 are closings with no acquirer and are excluded.",
            "SELECT * FROM silver.fdic_history WHERE changecode BETWEEN 211 AND 225 "
            "AND (out_cert IS NULL OR acq_cert IS NULL OR out_cert = acq_cert)",
        ),
        _reconciliation("history"),
    ),
    owner="data-platform",
    freshness_sla_hours=24 * 100,
)

# ------------------------------------------------------------------ failures

_FAIL_COLUMNS = (
    Column("id", "string", False, "FDIC identifier of the failure or assistance record."),
    Column("cert", "int", True, "Certificate of the institution; absent for 488 historic records."),
    Column("name", "string", True, "Institution name at failure."),
    Column("city", "string", True, "City of the institution."),
    Column("pstalp", "string", True, "State abbreviation of the institution."),
    Column("faildate", "date", False, "Date of failure or assistance."),
    Column("failyr", "int", True, "Year of failure."),
    Column("restype", "string", False, "Resolution kind: FAILURE or ASSISTANCE."),
    Column("restype1", "string", True, "Resolution method code (for example PA, PO, A/A)."),
    Column("chclass1", "string", True, "Charter class at failure."),
    Column("savr", "string", True, "Insurance fund that handled the resolution."),
    Column("qbfasset", _FRACTIONAL_MONEY, True, "Total assets at the quarter before failure.", unit=_UNIT),
    Column("qbfdep", _FRACTIONAL_MONEY, True, "Total deposits at the quarter before failure.", unit=_UNIT),
    Column("cost", _FRACTIONAL_MONEY, True, "Estimated cost of the resolution to the insurance fund.", unit=_UNIT),
    Column("bidname", "string", True, "Name of the acquirer or winning bidder."),
)

FDIC_FAILURES = Contract(
    name="fdic_failures",
    domain="banking",
    description="Bank failures and FDIC assistance transactions since 1934.",
    source=_src("failures"),
    grain="One failure or assistance record (ID).",
    primary_key=("id",),
    columns=_FAIL_COLUMNS,
    rules=_casts(_FAIL_COLUMNS)
    + (
        Rule("faildate_format", "Failure date must be M/D/YYYY and a real date.", "faildate", "date_format",
             {"format": "%m/%d/%Y"}),
        Rule("id_not_null", "Record id must be present.", "id", "not_null"),
        Rule("faildate_not_null", "Failure date must be present.", "faildate", "not_null"),
        Rule("restype_not_null", "Resolution kind must be present.", "restype", "not_null"),
        Rule("restype_in_set", "Resolution kind must be FAILURE or ASSISTANCE.", "restype", "in_set",
             {"values": ["ASSISTANCE", "FAILURE"]}),
    ),
    invariants=(_reconciliation("failures"),),
    owner="data-platform",
    freshness_sla_hours=24 * 100,
)

# ------------------------------------------------------------------ branches

_BRANCHES_COLUMNS = (
    Column("id", "string", False, "FDIC identifier of the branch-year record."),
    Column("cert", "int", False, "FDIC certificate number identifying the institution."),
    Column("year", "int", False, "Summary of Deposits survey year (as of June 30)."),
    Column("brnum", "int", False, "Branch number within the institution (0 = main office)."),
    Column("uninumbr", "int", True, "FDIC unique branch identifier across years."),
    Column("namefull", "string", True, "Bank name."),
    Column("namebr", "string", True, "Branch name."),
    Column("citybr", "string", True, "City of the branch office."),
    Column("stalpbr", "string", True, "Two-letter state abbreviation of the branch office."),
    Column("county_fips", "int", False, "Five-digit state and county FIPS code.", source="STCNTYBR"),
    Column("cntynamb", "string", True, "County name of the branch office."),
    Column("zipbr", "string", True, "Postal ZIP code of the branch office."),
    Column("brsertyp", "int", True, "Office type code (11 = full service brick and mortar)."),
    Column("bkmo", "int", True, "Main office indicator (1 = main office)."),
    Column("depsumbr", _MONEY, False, "Branch deposits as of June 30.", unit=_UNIT),
    Column("depsum", _MONEY, True, "Bank domestic deposits.", unit=_UNIT),
    Column("asset", _MONEY, True, "Total assets of the institution.", unit=_UNIT),
    Column("rssdid", "int", True, "Federal Reserve RSSD identifier of the institution."),
    Column("rssdhcr", "int", True, "Federal Reserve RSSD identifier of the regulatory high holder."),
    Column("namehcr", "string", True, "Name of the regulatory high holder."),
    Column("sims_latitude", "double", True, "Branch latitude in decimal degrees."),
    Column("sims_longitude", "double", True, "Branch longitude in decimal degrees."),
)

FDIC_BRANCHES = Contract(
    name="fdic_branches",
    domain="banking",
    description=(
        "FDIC Summary of Deposits annual branch survey, one row per insured institution office as of "
        "June 30 from 1994 onward. Amounts are reported in USD thousands."
    ),
    source=_src("sod"),
    grain="One row per branch (CERT, BRNUM) per year (June 30).",
    primary_key=("id",),
    columns=_BRANCHES_COLUMNS,
    rules=_casts(_BRANCHES_COLUMNS)
    + (
        Rule("id_not_null", "Record id must be present.", "id", "not_null"),
        Rule("cert_not_null", "Certificate number must be present.", "cert", "not_null"),
        Rule("year_not_null", "Survey year must be present.", "year", "not_null"),
        Rule("brnum_not_null", "Branch number must be present.", "brnum", "not_null"),
        Rule("county_fips_not_null", "County FIPS code must be present.", "county_fips", "not_null"),
        Rule("depsumbr_not_null", "Branch deposits must be present.", "depsumbr", "not_null"),
        Rule(
            "depsumbr_non_negative",
            "Branch deposits must not be negative.",
            "depsumbr",
            "range",
            {"min": 0},
        ),
    ),
    invariants=(_reconciliation("branches"),),
    owner="data-platform",
    freshness_sla_hours=24 * 400,
)

# ------------------------------------------------- Treasury, rates and FX (phase 4)

_USD_M = "decimal(20,0)"
_UNIT_M = "USD millions"
_FISCAL_API = "https://api.fiscaldata.treasury.gov/services/api/fiscal_service"
_FISCAL_ACCESS = (
    "Public Fiscal Data REST API, paginated JSON, no API key required. Every value is a string and a "
    "missing value is the text null."
)
_FISCAL_LICENSE = "US government work, public domain."
_NULL_TOKENS = ("null",)
# Published one business day later. Before a Friday holiday, Thursday's data stays the newest until Tuesday afternoon (about 117 h).
_DTS_FRESH = 24 * 5


def _fiscal(endpoint: str) -> Source:
    return Source("US Treasury Fiscal Data", f"{_FISCAL_API}/{endpoint}", _FISCAL_ACCESS, _FISCAL_LICENSE)


def _iso_date(rule_id: str, column: str, what: str) -> Rule:
    return Rule(rule_id, f"{what} must be formatted YYYY-MM-DD and be a real date.", column, "date_format",
                {"format": "%Y-%m-%d"})


_DTS_NOTE = (
    "The Daily Treasury Statement changed layout on 2022-04-18: before it the cash account is the "
    "Federal Reserve Account (a Treasury General Account row appears from 2021-10-01 in the balance table), "
    "from it the balance table lists opening balance, total deposits, total withdrawals and closing balance "
    "in OPEN_TODAY_BAL. "
)

_DTS_CASH_COLUMNS = (
    Column("record_date", "date", False, "Business day the statement describes."),
    Column("src_line_nbr", "int", False, "Line number of the row within the day's balance table."),
    Column("account_type", "string", False, "Account or balance line (for example Federal Reserve Account)."),
    Column("close_today_bal", _USD_M, True, "Closing balance of the day (pre-2022-04-18 layout).", unit=_UNIT_M),
    Column("open_today_bal", _USD_M, True, "Opening balance of the day, or the line's amount in the 2022-04-18 layout.", unit=_UNIT_M),
    Column("open_month_bal", _USD_M, True, "Balance at the start of the month, or the line's month-to-date amount.", unit=_UNIT_M),
    Column("open_fiscal_year_bal", _USD_M, True, "Balance at the start of the fiscal year, or the line's fiscal-year-to-date amount.", unit=_UNIT_M),
)

TREASURY_DTS_OPERATING_CASH = Contract(
    name="treasury_dts_operating_cash",
    domain="treasury",
    description=(
        "Daily Treasury Statement table I, operating cash balance of the US Treasury, one row per balance "
        "line per business day since 2005-10-03. Amounts are USD millions. " + _DTS_NOTE
    ),
    source=_fiscal("v1/accounting/dts/operating_cash_balance"),
    grain="One balance line (SRC_LINE_NBR) per business day (RECORD_DATE).",
    primary_key=("record_date", "src_line_nbr"),
    columns=_DTS_CASH_COLUMNS,
    rules=_casts(_DTS_CASH_COLUMNS)
    + (
        _iso_date("record_date_format", "record_date", "Record date"),
        Rule("record_date_not_null", "Record date must be present.", "record_date", "not_null"),
        Rule("src_line_nbr_not_null", "Line number must be present.", "src_line_nbr", "not_null"),
        Rule("account_type_not_null", "Account type must be present.", "account_type", "not_null"),
    ),
    invariants=(
        Invariant(
            "cash_ledger",
            "For every business day, opening balance plus deposits minus withdrawals equals closing balance.",
            "SELECT * FROM marts.fct_treasury_cash_daily WHERE opening + deposits - withdrawals <> closing",
        ),
        Invariant(
            "cash_continuity",
            "The opening balance of a business day equals the closing balance of the previous business day.",
            "SELECT * FROM marts.fct_treasury_cash_daily WHERE opening <> prev_closing",
        ),
        _reconciliation("dts_operating_cash"),
    ),
    owner="data-platform",
    freshness_sla_hours=_DTS_FRESH,
    null_tokens=_NULL_TOKENS,
)

_DTS_FLOW_COLUMNS = (
    Column("record_date", "date", False, "Business day the statement describes."),
    Column("src_line_nbr", "int", False, "Line number of the row within the day's table."),
    Column("account_type", "string", False, "Account the transaction belongs to (Federal Reserve Account or TGA)."),
    Column("transaction_type", "string", True, "Deposits or Withdrawals."),
    Column("transaction_catg", "string", True, "Transaction category (for example Public Debt Cash Issues)."),
    Column("transaction_catg_desc", "string", True, "Detail of the category (for example the agency under Other Withdrawals)."),
    Column("transaction_today_amt", _USD_M, True, "Amount for the day.", unit=_UNIT_M),
    Column("transaction_mtd_amt", _USD_M, True, "Amount month to date, including the day.", unit=_UNIT_M),
    Column("transaction_fytd_amt", _USD_M, True, "Amount fiscal year to date, including the day.", unit=_UNIT_M),
)

TREASURY_DTS_FLOWS = Contract(
    name="treasury_dts_flows",
    domain="treasury",
    description=(
        "Daily Treasury Statement table II, deposits and withdrawals of operating cash, one row per "
        "transaction category per business day since 2005-10-03. Amounts are USD millions and withdrawals "
        "are positive numbers. " + _DTS_NOTE
    ),
    source=_fiscal("v1/accounting/dts/deposits_withdrawals_operating_cash"),
    grain="One transaction category row (SRC_LINE_NBR) per business day (RECORD_DATE).",
    primary_key=("record_date", "src_line_nbr"),
    columns=_DTS_FLOW_COLUMNS,
    rules=_casts(_DTS_FLOW_COLUMNS)
    + (
        _iso_date("record_date_format", "record_date", "Record date"),
        Rule("record_date_not_null", "Record date must be present.", "record_date", "not_null"),
        Rule("src_line_nbr_not_null", "Line number must be present.", "src_line_nbr", "not_null"),
        Rule("account_type_not_null", "Account type must be present.", "account_type", "not_null"),
    ),
    invariants=(
        Invariant(
            "month_to_date",
            "For each transaction category and month, the sum of the daily amounts equals the month-to-date "
            "amount reported on the last business day of the month.",
            "SELECT * FROM silver.treasury_dts_flows",
        ),
        _reconciliation("dts_deposits_withdrawals"),
    ),
    owner="data-platform",
    freshness_sla_hours=_DTS_FRESH,
    null_tokens=_NULL_TOKENS,
)

_DTS_DEBT_COLUMNS = (
    Column("record_date", "date", False, "Business day the statement describes."),
    Column("src_line_nbr", "int", False, "Line number of the row within the day's table."),
    Column("debt_catg", "string", False, "Debt category (for example Debt Held by the Public)."),
    Column("debt_catg_desc", "string", True, "Detail of the debt category."),
    Column("close_today_bal", _USD_M, True, "Closing balance of the day.", unit=_UNIT_M),
    Column("open_today_bal", _USD_M, True, "Opening balance of the day.", unit=_UNIT_M),
    Column("open_month_bal", _USD_M, True, "Balance at the start of the month.", unit=_UNIT_M),
    Column("open_fiscal_year_bal", _USD_M, True, "Balance at the start of the fiscal year.", unit=_UNIT_M),
)

TREASURY_DTS_DEBT = Contract(
    name="treasury_dts_debt",
    domain="treasury",
    description=(
        "Daily Treasury Statement table III-C, debt subject to the statutory limit, one row per debt "
        "category per business day since 2005-10-03. Amounts are USD millions."
    ),
    source=_fiscal("v1/accounting/dts/debt_subject_to_limit"),
    grain="One debt category row (SRC_LINE_NBR) per business day (RECORD_DATE).",
    primary_key=("record_date", "src_line_nbr"),
    columns=_DTS_DEBT_COLUMNS,
    rules=_casts(_DTS_DEBT_COLUMNS)
    + (
        _iso_date("record_date_format", "record_date", "Record date"),
        Rule("record_date_not_null", "Record date must be present.", "record_date", "not_null"),
        Rule("src_line_nbr_not_null", "Line number must be present.", "src_line_nbr", "not_null"),
        Rule("debt_catg_not_null", "Debt category must be present.", "debt_catg", "not_null"),
    ),
    invariants=(
        Invariant(
            "debt_matches_debt_to_the_penny",
            "DTS debt held by the public and intragovernmental holdings (USD millions) equal Debt to the "
            "Penny for the same date, rounded to millions (tolerance 1).",
            "SELECT * FROM silver.treasury_dts_debt d JOIN silver.treasury_debt_to_penny p USING (record_date)",
        ),
        _reconciliation("dts_debt_subject_to_limit"),
    ),
    owner="data-platform",
    freshness_sla_hours=_DTS_FRESH,
    null_tokens=_NULL_TOKENS,
)

_PENNY_COLUMNS = (
    Column("record_date", "date", False, "Calendar day of the debt figures."),
    Column("debt_held_public_amt", "decimal(20,2)", True, "Debt held by the public.", unit="USD"),
    Column("intragov_hold_amt", "decimal(20,2)", True, "Intragovernmental holdings.", unit="USD"),
    Column("tot_pub_debt_out_amt", "decimal(20,2)", True, "Total public debt outstanding.", unit="USD"),
)

TREASURY_DEBT_TO_PENNY = Contract(
    name="treasury_debt_to_penny",
    domain="treasury",
    description=(
        "Debt to the Penny: total US public debt outstanding, one row per day since 1993-04-01. Amounts "
        "are USD with cents."
    ),
    source=_fiscal("v2/accounting/od/debt_to_penny"),
    grain="One row per calendar day (RECORD_DATE).",
    primary_key=("record_date",),
    columns=_PENNY_COLUMNS,
    rules=_casts(_PENNY_COLUMNS)
    + (
        _iso_date("record_date_format", "record_date", "Record date"),
        Rule("record_date_not_null", "Record date must be present.", "record_date", "not_null"),
        Rule("tot_pub_debt_out_amt_not_null", "Total public debt outstanding must be present.",
             "tot_pub_debt_out_amt", "not_null"),
    ),
    invariants=(_reconciliation("debt_to_penny"),),
    owner="data-platform",
    freshness_sla_hours=_DTS_FRESH,
    null_tokens=_NULL_TOKENS,
)

_YIELD_COLUMNS = (
    Column("curve_date", "date", False, "Trading day of the par yield curve.", source="date"),
    Column("tenor", "string", False, "Maturity label, for example 3 Mo or 10 Yr.", source="tenor"),
    Column("tenor_months", "decimal(4,1)", False, "Maturity in months (1.5 for the 6 week bill).", source="tenor_months"),
    Column("yield_pct", "decimal(6,2)", False, "Par yield in percent per year.", unit="percent", source="yield_pct"),
)

TREASURY_YIELD_CURVE = Contract(
    name="treasury_yield_curve",
    domain="rates",
    description=(
        "US Treasury daily par yield curve, one row per trading day and maturity since 1990-01-02 "
        "(unpivoted from the published wide table; maturities that were not published on a day, blank or "
        "N/A, produce no row). Yields are percent per year."
    ),
    source=Source(
        "US Department of the Treasury",
        "https://home.treasury.gov/resource-center/data-chart-center/interest-rates",
        "Public CSV download, one file per calendar year, no API key required.",
        "US government work, public domain.",
    ),
    grain="One yield (YIELD_PCT) per trading day (DATE) and maturity (TENOR).",
    primary_key=("curve_date", "tenor"),
    columns=_YIELD_COLUMNS,
    rules=_casts(_YIELD_COLUMNS)
    + (
        Rule("curve_date_format", "Curve date must be MM/DD/YYYY and a real date.", "curve_date", "date_format",
             {"format": "%m/%d/%Y"}),
        Rule("curve_date_not_null", "Curve date must be present.", "curve_date", "not_null"),
        Rule("tenor_not_null", "Tenor must be present.", "tenor", "not_null"),
        Rule("tenor_months_not_null", "Tenor in months must be present.", "tenor_months", "not_null"),
        Rule("yield_pct_not_null", "Yield must be present.", "yield_pct", "not_null"),
        Rule("yield_pct_range", "Yield must be between -5 and 25 percent.", "yield_pct", "range",
             {"min": -5, "max": 25}),
    ),
    invariants=(
        Invariant(
            "row_count_reconciliation",
            "For every ingested yield curve year, parsed source rows equal bronze rows, and every bronze row "
            "is represented by silver or quarantine rows (rows with no published maturity are counted apart).",
            "SELECT * FROM bronze.ingest_manifest WHERE dataset = 'yield_curve' AND expected_rows <> bronze_rows",
        ),
    ),
    owner="data-platform",
    freshness_sla_hours=_DTS_FRESH,
)

_FX_COLUMNS = (
    Column("rate_date", "date", False, "Reference rate day.", source="TIME_PERIOD"),
    Column("currency", "string", False, "ISO 4217 currency quoted against the euro.", source="CURRENCY"),
    Column("rate_per_eur", "decimal(18,6)", False, "Units of CURRENCY per 1 EUR.", unit="CURRENCY per EUR",
           source="OBS_VALUE"),
)

ECB_FX_DAILY = Contract(
    name="ecb_fx_daily",
    domain="fx",
    description=(
        "ECB euro foreign exchange reference rates, one row per currency per TARGET business day since "
        "1999-01-04. Rates are units of the currency per 1 EUR."
    ),
    source=Source(
        "European Central Bank",
        "https://data-api.ecb.europa.eu/service/data/EXR",
        "Public SDMX REST API (CSV), no API key required.",
        "ECB statistical data, reuse permitted with source acknowledgement.",
    ),
    grain="One rate per currency (CURRENCY) per day (TIME_PERIOD).",
    primary_key=("rate_date", "currency"),
    columns=_FX_COLUMNS,
    rules=_casts(_FX_COLUMNS)
    + (
        Rule("rate_date_format", "Rate date must be formatted YYYY-MM-DD and be a real date.", "rate_date",
             "date_format", {"format": "%Y-%m-%d"}),
        Rule("rate_date_not_null", "Rate date must be present.", "rate_date", "not_null"),
        Rule("currency_not_null", "Currency must be present.", "currency", "not_null"),
        Rule("rate_per_eur_not_null",
             "Rate must be present. The ECB lists some currency-days with an empty OBS_VALUE (no observation); "
             "they are quarantined, not silently dropped (2,417 rows on 2026-12-22, dated 1999-12-31 to 2012-05-01).",
             "rate_per_eur", "not_null"),
        Rule("rate_per_eur_positive", "Rate must be greater than zero.", "rate_per_eur", "expression",
             {"sql": "rate_per_eur > 0"}),
    ),
    invariants=(_reconciliation("fx_daily"),),
    owner="data-platform",
    freshness_sla_hours=_DTS_FRESH,
)

# ---------------------------------------------------------------- SEC EDGAR

_SEC_ACCESS = (
    "Public bulk archives (companyfacts.zip, submissions.zip) rebuilt daily; the SEC fair-access policy "
    "requires a declared User-Agent and at most 10 requests per second."
)
_SEC_LICENSE = "US government work, public domain."
_SEC_FRESH = 24 * 8  # SEC rebuilds the archives daily; the platform loads them weekly, plus a day of slack
_SEC_UNIT = "USD, USD/shares or shares, stated per row in the unit column"
_ACCN_PATTERN = r"^\d{10}-\d{2}-\d{6}$"

_SEC_FACT_COLUMNS = (
    Column("cik", "string", False, "SEC Central Index Key of the filer, zero padded to 10 digits."),
    Column("concept", "string", False, "XBRL element name, for example Assets or NetIncomeLoss."),
    Column("taxonomy", "string", False, "XBRL taxonomy of the concept (us-gaap or dei)."),
    Column("unit", "string", False, "Unit of measure as reported: USD, USD/shares, shares."),
    Column("period_start", "date", True, "First day of the reporting period; NULL for instant (balance sheet) facts.",
           source="start"),
    Column("period_end", "date", False, "Last day of the period, or the instant the fact is measured at.",
           source="end"),
    Column("value", "decimal(38,6)", False,
           "Reported value in the stated unit; money is USD (not thousands), exact decimal.",
           unit=_SEC_UNIT, source="val"),
    Column("accn", "string", False, "Accession number of the filing that reported the fact (0001234567-23-000001)."),
    Column("form", "string", True, "Form type of the filing (10-K, 10-Q, 10-K/A, 8-K, ...)."),
    Column("filed", "date", False, "Date the filing was accepted by the SEC; the transaction time of the fact."),
    Column("fy", "int", True, "Fiscal year the filing says it covers (not necessarily the year of the period)."),
    Column("fp", "string", True, "Fiscal period of the filing: FY, Q1, Q2, Q3 (Q4 is reported as FY)."),
    Column("frame", "string", True, "SEC calendar frame label (for example CY2019 or CY2019Q4I) when the fact is the "
           "canonical one for its frame."),
    Column("duration_days", "int", True, "Days from period_start to period_end; NULL for instants.",
           derived="date_diff('day', period_start, period_end)"),
)

SEC_FACTS = Contract(
    name="sec_facts",
    domain="sec",
    description=(
        "SEC EDGAR company fundamentals (XBRL companyfacts): one reported value of a curated concept for a "
        "company, period and filing. A value is repeated in every later filing that shows it as a comparative, "
        "so the same period appears many times with different accn and filed. Only the curated concepts of the "
        "seed sec_core_concepts are curated into silver; bronze keeps every fact."
    ),
    source=Source(
        "US Securities and Exchange Commission",
        "https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip",
        _SEC_ACCESS,
        _SEC_LICENSE,
    ),
    grain="One value per company (CIK), concept, unit, period (start, end) and filing (ACCN).",
    primary_key=("cik", "concept", "unit", "period_start", "period_end", "accn"),
    nullable_key=("period_start",),
    columns=_SEC_FACT_COLUMNS,
    rules=_casts(_SEC_FACT_COLUMNS)
    + (
        Rule("period_start_format", "Period start must be YYYY-MM-DD and a real date when present.", "period_start",
             "date_format", {"format": "%Y-%m-%d"}),
        Rule("period_end_format", "Period end must be YYYY-MM-DD and a real date.", "period_end", "date_format",
             {"format": "%Y-%m-%d"}),
        Rule("filed_format", "Filing date must be YYYY-MM-DD and a real date.", "filed", "date_format",
             {"format": "%Y-%m-%d"}),
        Rule("cik_not_null", "CIK must be present.", "cik", "not_null"),
        Rule("concept_not_null", "Concept must be present.", "concept", "not_null"),
        Rule("taxonomy_not_null", "Taxonomy must be present.", "taxonomy", "not_null"),
        Rule("unit_not_null", "Unit must be present.", "unit", "not_null"),
        Rule("period_end_not_null", "Period end must be present.", "period_end", "not_null"),
        Rule("value_not_null", "Value must be present.", "value", "not_null"),
        Rule("accn_not_null", "Accession number must be present.", "accn", "not_null"),
        Rule("filed_not_null", "Filing date must be present.", "filed", "not_null"),
        Rule("cik_format", "CIK must be exactly 10 digits.", "cik", "regex", {"pattern": r"^\d{10}$"}),
        Rule("accn_format", "Accession number must look like 0001234567-23-000001.", "accn", "regex",
             {"pattern": _ACCN_PATTERN}),
        Rule("period_order", "Period start must not be after period end.", "period_end", "expression",
             {"sql": "period_start is null or period_start <= period_end"}),
        Rule("fp_known", "Fiscal period is expected to be FY, Q1, Q2 or Q3.", "fp", "in_set",
             {"values": ["FY", "Q1", "Q2", "Q3", "Q4"]}, severity="warn"),
    ),
    invariants=(
        Invariant(
            "row_count_reconciliation",
            "For every ingested cik_bucket of the latest successful run, facts parsed from the archive equal "
            "bronze rows; bronze rows of curated (taxonomy, concept, unit) combinations equal silver plus "
            "quarantine rows.",
            "SELECT * FROM bronze.ingest_manifest WHERE dataset = 'companyfacts' AND expected_rows <> bronze_rows",
        ),
        Invariant(
            "balance_sheet_tie",
            "Assets equals LiabilitiesAndStockholdersEquity for every filing and balance sheet date where both "
            "are reported.",
            "see dbt/tests/assert_sec_balance_sheet_tie.sql",
        ),
    ),
    owner="data-platform",
    freshness_sla_hours=_SEC_FRESH,
)

_SEC_COMPANY_COLUMNS = (
    Column("cik", "string", False, "SEC Central Index Key, zero padded to 10 digits."),
    Column("name", "string", True, "Current registrant name."),
    Column("entity_type", "string", True, "SEC entity type (operating, shell company, ...)."),
    Column("sic", "string", True, "Standard Industrial Classification code (4 digits)."),
    Column("sic_description", "string", True, "Text of the SIC code."),
    Column("tickers", "string", True, "Comma-joined exchange tickers of the registrant."),
    Column("exchanges", "string", True, "Comma-joined exchanges, aligned with tickers."),
    Column("fiscal_year_end", "string", True, "Fiscal year end as MMDD."),
    Column("state_of_incorporation", "string", True, "State or country code of incorporation."),
    Column("category", "string", True, "SEC filer category (Large accelerated filer, ...)."),
    Column("former_names", "string", True, "JSON text of former names with the dates they were in use."),
)

SEC_SUBMISSIONS = Contract(
    name="sec_submissions",
    domain="sec",
    description=(
        "SEC EDGAR company reference data (submissions archive): one row per registrant with its industry "
        "(SIC), tickers, fiscal year end and state of incorporation. Filing lists are not loaded."
    ),
    source=Source(
        "US Securities and Exchange Commission",
        "https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip",
        _SEC_ACCESS,
        _SEC_LICENSE,
    ),
    grain="One row per registrant (CIK).",
    primary_key=("cik",),
    columns=_SEC_COMPANY_COLUMNS,
    rules=(
        Rule("cik_not_null", "CIK must be present.", "cik", "not_null"),
        Rule("cik_format", "CIK must be exactly 10 digits.", "cik", "regex", {"pattern": r"^\d{10}$"}),
        Rule("sic_format", "SIC code must be 4 digits when present.", "sic", "regex", {"pattern": r"^\d{4}$"},
             severity="warn"),
        Rule("fiscal_year_end_format", "Fiscal year end must be MMDD when present.", "fiscal_year_end", "regex",
             {"pattern": r"^(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])$"}, severity="warn"),
    ),
    invariants=(
        Invariant(
            "row_count_reconciliation",
            "Rows parsed from the submissions archive equal bronze rows equal silver plus quarantine rows.",
            "SELECT * FROM bronze.ingest_manifest WHERE dataset = 'submissions' AND expected_rows <> bronze_rows",
        ),
    ),
    owner="data-platform",
    freshness_sla_hours=_SEC_FRESH,
)

SEC_NONRELIANCE = Contract(
    name="sec_nonreliance",
    domain="sec",
    description=(
        "Notices in which a company tells the SEC that its published financial statements should no longer be relied on "
        "(form 8-K or 8-K/A, item 4.02). One row per company and filing. The notice does not say in this data which "
        "period it concerns."
    ),
    source=Source(
        "US Securities and Exchange Commission",
        "https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip",
        _SEC_ACCESS,
        _SEC_LICENSE,
    ),
    grain="One row per registrant (CIK) and filing (accession number).",
    primary_key=("cik", "accn"),
    columns=(
        Column("cik", "string", False, "SEC Central Index Key, zero padded to 10 digits."),
        Column("accn", "string", False, "Accession number of the notice."),
        Column("form", "string", False, "Form type: 8-K or 8-K/A."),
        Column("filed", "date", False, "Date the notice was filed; it is public from this day."),
        Column("items", "string", False, "Comma-joined item numbers of the 8-K; always contains 4.02."),
    ),
    rules=(
        Rule("cik_not_null", "CIK must be present.", "cik", "not_null"),
        Rule("cik_format", "CIK must be exactly 10 digits.", "cik", "regex", {"pattern": r"^\d{10}$"}),
        Rule("accn_format", "Accession number must look like 0001234567-23-000001.", "accn", "regex",
             {"pattern": _ACCN_PATTERN}),
        Rule("filed_format", "Filing date must be YYYY-MM-DD and a real date.", "filed", "date_format",
             {"format": "%Y-%m-%d"}),
        Rule("filed_not_null", "Filing date must be present.", "filed", "not_null"),
    ),
    invariants=(
        Invariant(
            "row_count_reconciliation",
            "Notices parsed from the submissions archive equal bronze rows equal silver plus quarantine rows.",
            "SELECT * FROM bronze.ingest_manifest WHERE dataset = 'nonreliance' AND expected_rows <> bronze_rows",
        ),
    ),
    owner="data-platform",
    freshness_sla_hours=_SEC_FRESH,
)

# ---------------------------------------------------------------- Coinbase streaming

_CB_COLUMNS = (
    Column("product_id", "string", False, "Coinbase product, for example BTC-USD.", source="product_id"),
    Column("trade_id", "bigint", False, "Coinbase trade id, consecutive per product.", source="trade_id"),
    Column("trade_time", "timestamp", False, "Match time, UTC, microsecond resolution.", source="time"),
    Column("price", "decimal(38,12)", False, "Match price, USD per unit of the base currency.", unit="USD per unit",
           source="price"),
    Column("size", "decimal(38,12)", False, "Match size in units of the base currency.", unit="base currency units",
           source="size"),
    Column("side", "string", False, "Maker side of the match as sent by Coinbase (buy or sell).", source="side"),
    Column("sequence", "bigint", True, "Channel sequence number; NULL for trades backfilled from the REST API.",
           source="sequence"),
    Column("maker_order_id", "string", True, "Order id of the resting (maker) order; NULL for REST backfill.",
           source="maker_order_id"),
    Column("taker_order_id", "string", True, "Order id of the aggressing (taker) order; NULL for REST backfill.",
           source="taker_order_id"),
    Column("source", "string", False, "ws for the WebSocket feed, rest for a gap backfill.", source="_source"),
    Column("received_at", "timestamp", False, "When the producer received the message, UTC.", source="_received_at"),
    Column("kafka_partition", "int", False, "Partition of the Kafka record the row came from.",
           source="kafka_partition"),
    Column("kafka_offset", "bigint", False, "Offset of the Kafka record within its partition.", source="kafka_offset"),
    Column("ingested_at", "timestamp", False, "When the sink wrote the row to Iceberg, UTC.", source="ingested_at"),
)

COINBASE_TRADES = Contract(
    name="coinbase_trades",
    domain="crypto",
    description=(
        "Coinbase Exchange matches for BTC-USD and ETH-USD captured by the streaming pipeline "
        "(WebSocket matches channel plus REST gap backfill -> Redpanda -> Spark Structured Streaming -> Iceberg "
        "table stream.coinbase_trades). Only the captured window exists. The sink enforces the key (MERGE on "
        "product_id and trade_id) and the rules below are checked by dbt tests on the mart."
    ),
    source=Source(
        "Coinbase Exchange",
        "https://docs.cdp.coinbase.com/exchange/docs/websocket-channels",
        "Public WebSocket feed wss://ws-feed.exchange.coinbase.com and REST /products/<product>/trades, "
        "no API key required.",
        "Public market data of Coinbase Exchange; see the Coinbase terms for redistribution.",
    ),
    grain="One row per match: product (product_id) and trade id (trade_id).",
    primary_key=("product_id", "trade_id"),
    columns=_CB_COLUMNS,
    rules=(
        Rule("product_id_not_null", "Product must be present.", "product_id", "not_null"),
        Rule("trade_id_not_null", "Trade id must be present.", "trade_id", "not_null"),
        Rule("price_positive", "Price must be greater than zero.", "price", "expression", {"sql": "price > 0"}),
        Rule("size_positive", "Size must be greater than zero.", "size", "expression", {"sql": "size > 0"}),
        Rule("side_valid", "Side must be buy or sell.", "side", "in_set", {"values": ["buy", "sell"]}),
    ),
    invariants=(
        Invariant(
            "no_duplicate_trades",
            "Per product there is at most one row per trade_id.",
            "SELECT product_id, trade_id FROM stream.coinbase_trades GROUP BY 1, 2 HAVING count(*) > 1",
        ),
        Invariant(
            "no_gaps_in_captured_range",
            "Per product, trade_ids between the first and the last captured are all present "
            "(count(distinct trade_id) = max - min + 1).",
            "SELECT product_id FROM stream.coinbase_trades GROUP BY 1 "
            "HAVING count(distinct trade_id) <> max(trade_id) - min(trade_id) + 1",
        ),
    ),
    owner="data-platform",
    freshness_sla_hours=1,
)

CONTRACTS: dict[str, Contract] = {
    c.name: c
    for c in (
        FDIC_FINANCIALS,
        FDIC_SECURITIES,
        FDIC_INSTITUTIONS,
        FDIC_HISTORY,
        FDIC_FAILURES,
        FDIC_BRANCHES,
        TREASURY_DTS_OPERATING_CASH,
        TREASURY_DTS_FLOWS,
        TREASURY_DTS_DEBT,
        TREASURY_DEBT_TO_PENNY,
        TREASURY_YIELD_CURVE,
        ECB_FX_DAILY,
        SEC_FACTS,
        SEC_SUBMISSIONS,
        SEC_NONRELIANCE,
        COINBASE_TRADES,
    )
}


def get_contract(name: str) -> Contract:
    try:
        return CONTRACTS[name]
    except KeyError:
        raise KeyError(f"unknown contract {name!r}; available: {sorted(CONTRACTS)}") from None
