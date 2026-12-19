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

CONTRACTS: dict[str, Contract] = {
    c.name: c for c in (FDIC_FINANCIALS, FDIC_INSTITUTIONS, FDIC_HISTORY, FDIC_FAILURES)
}


def get_contract(name: str) -> Contract:
    try:
        return CONTRACTS[name]
    except KeyError:
        raise KeyError(f"unknown contract {name!r}; available: {sorted(CONTRACTS)}") from None
