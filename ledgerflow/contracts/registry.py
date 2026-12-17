"""Registry of declared data contracts."""

from __future__ import annotations

from .model import Column, Contract, Invariant, Rule, Source

_MONEY = "decimal(20,0)"
_UNIT = "USD thousands"

FDIC_FINANCIALS_CORE = Contract(
    name="fdic_financials_core",
    domain="banking",
    description=(
        "Core balance sheet and income fields from FDIC call reports, one row per insured "
        "institution per quarterly report date. Amounts are reported in USD thousands."
    ),
    source=Source(
        publisher="FDIC",
        url="https://banks.data.fdic.gov/api/financials",
        access_notes="Public BankFind REST API, paginated JSON, no API key required.",
        license_notes="US government work, public domain.",
    ),
    grain="One row per institution (CERT) per report date (REPDTE).",
    primary_key=("CERT", "REPDTE"),
    columns=(
        Column("CERT", "int", False, "FDIC certificate number identifying the institution."),
        Column("REPDTE", "string", False, "Report date of the call report, formatted YYYYMMDD."),
        Column("ASSET", _MONEY, True, "Total assets.", unit=_UNIT),
        Column("LIAB", _MONEY, True, "Total liabilities.", unit=_UNIT),
        Column("EQ", _MONEY, True, "Total equity capital.", unit=_UNIT),
        Column("DEP", _MONEY, True, "Total deposits.", unit=_UNIT),
        Column("NETINC", _MONEY, True, "Net income, year to date.", unit=_UNIT),
    ),
    rules=(
        Rule("cert_not_null", "Certificate number must be present.", "CERT", "not_null"),
        Rule("repdte_not_null", "Report date must be present.", "REPDTE", "not_null"),
        Rule("repdte_format", "Report date must be formatted YYYYMMDD.", "REPDTE", "date_format",
             {"format": "%Y%m%d"}),
        Rule("asset_non_negative", "Total assets must not be negative.", "ASSET", "range", {"min": 0}),
        Rule("dep_non_negative", "Total deposits must not be negative.", "DEP", "range", {"min": 0}),
    ),
    invariants=(
        Invariant(
            "balance_sheet_identity",
            "For every row, total assets equal total liabilities plus equity capital.",
            "SELECT * FROM silver.fdic_financials_core WHERE asset <> liab + eq",
        ),
        Invariant(
            "industry_totals_match_fdic",
            "The sum of each amount by report date equals the aggregate published by FDIC.",
            "SELECT repdte, SUM(asset) FROM silver.fdic_financials_core GROUP BY repdte",
        ),
        Invariant(
            "no_reports_after_failure",
            "A failed institution files no call report after its failure date.",
            "SELECT f.cert FROM silver.fdic_financials_core f JOIN silver.fdic_failures x "
            "ON f.cert = x.cert WHERE f.repdte > x.faildate",
        ),
    ),
    owner="data-platform",
    freshness_sla_hours=24 * 100,
)

CONTRACTS: dict[str, Contract] = {FDIC_FINANCIALS_CORE.name: FDIC_FINANCIALS_CORE}


def get_contract(name: str) -> Contract:
    try:
        return CONTRACTS[name]
    except KeyError:
        raise KeyError(f"unknown contract {name!r}; available: {sorted(CONTRACTS)}") from None
