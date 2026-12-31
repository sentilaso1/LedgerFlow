"""Domain definitions, warehouse schemas, and table mappings for orchestration."""

from __future__ import annotations

import re
from dataclasses import dataclass

CATALOG = "iceberg"

SCHEMA_BRONZE = "bronze"
SCHEMA_STAGING = "staging"
SCHEMA_SILVER = "silver"
SCHEMA_QUARANTINE = "quarantine"
SCHEMA_MARTS = "marts"
SCHEMA_DS = "ds"
SCHEMA_STREAM = "stream"
SCHEMA_PUBLISHED = "published"

ICEBERG_SCHEMAS: tuple[str, ...] = (
    SCHEMA_BRONZE,
    SCHEMA_STAGING,
    SCHEMA_SILVER,
    SCHEMA_QUARANTINE,
    SCHEMA_MARTS,
    SCHEMA_DS,
    SCHEMA_STREAM,
)
GOLD_SCHEMAS: tuple[str, ...] = (SCHEMA_MARTS, SCHEMA_DS)

MANIFEST_TABLE = "ingest_manifest"
SEC_CURATED_STAGING_TABLE = "stg_sec__facts_curated"
STREAM_TRADES_TABLE = "coinbase_trades"
STREAM_QUARANTINE_TABLE = "coinbase_trades_quarantine"
STREAM_BATCHES_TABLE = "sink_batches"
CRYPTO_MART_TABLE = "fct_crypto_trade"

SLA_BASIS_DATA_DATE = "data_date"
SLA_BASIS_LAST_LOAD = "last_successful_load"
SLA_BASIS_INGESTED_AT = "ingested_at"

YIELD_CURVE_RECON_NOTE = (
    "bronze is wide and silver is long; wide/long check is dbt test assert_macro_row_count_reconciliation"
)
COMPANYFACTS_RECON_NOTE = "silver + quarantine reconciled against staging.stg_sec__facts_curated"

_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def check_ident(value: str) -> str:
    """Return `value` when it is a valid lower-case SQL identifier; raise ValueError otherwise."""
    if not _IDENT_RE.match(value):
        raise ValueError(f"invalid SQL identifier: {value!r}")
    return value


@dataclass(frozen=True)
class GoldTable:
    """A gold table in `marts` or `ds` published as a snapshot-pinned view in `published`."""

    schema: str
    name: str

    def __post_init__(self) -> None:
        if self.schema not in GOLD_SCHEMAS:
            raise ValueError(f"gold schema must be one of {GOLD_SCHEMAS}, got {self.schema!r}")
        check_ident(self.name)

    @property
    def qualified_name(self) -> str:
        return f"{self.schema}.{self.name}"

    @property
    def trino_table(self) -> str:
        return f"{CATALOG}.{self.schema}.{self.name}"

    @property
    def published_view(self) -> str:
        return f"{CATALOG}.{SCHEMA_PUBLISHED}.{self.name}"


@dataclass(frozen=True)
class ReconcileDatasetSpec:
    """Mapping from a manifest dataset to its bronze, accountable, silver, and quarantine tables."""

    dataset: str
    bronze_table: str
    silver_table: str
    quarantine_table: str
    accountable_schema: str = SCHEMA_BRONZE
    accountable_table: str | None = None
    check_processed: bool = True
    default_note: str | None = None

    def __post_init__(self) -> None:
        check_ident(self.dataset)
        check_ident(self.bronze_table)
        check_ident(self.silver_table)
        check_ident(self.quarantine_table)
        check_ident(self.accountable_schema)
        if self.accountable_table is not None:
            check_ident(self.accountable_table)

    @property
    def effective_accountable_table(self) -> str:
        return self.accountable_table or self.bronze_table


@dataclass(frozen=True)
class SlaDatasetSpec:
    """Freshness SLA evaluation rule linking a contract to its warehouse timestamp source."""

    contract_name: str
    basis: str
    manifest_dataset: str | None = None
    table_schema: str | None = None
    table_name: str | None = None
    column_name: str | None = None

    def __post_init__(self) -> None:
        check_ident(self.contract_name)
        if self.basis not in (SLA_BASIS_DATA_DATE, SLA_BASIS_LAST_LOAD, SLA_BASIS_INGESTED_AT):
            raise ValueError(f"unsupported SLA basis: {self.basis!r}")
        if self.manifest_dataset is not None:
            check_ident(self.manifest_dataset)
        if self.table_schema is not None:
            check_ident(self.table_schema)
        if self.table_name is not None:
            check_ident(self.table_name)
        if self.column_name is not None:
            check_ident(self.column_name)


@dataclass(frozen=True)
class DomainSpec:
    """Single source of truth for one pipeline domain."""

    name: str
    ingest_commands: tuple[str, ...]
    dbt_select: str
    gold_tables: tuple[GoldTable, ...]
    reconcile_datasets: tuple[ReconcileDatasetSpec, ...]
    sla_datasets: tuple[SlaDatasetSpec, ...]
    is_streaming: bool = False

    def __post_init__(self) -> None:
        check_ident(self.name)
        for cmd in self.ingest_commands:
            check_ident(cmd)

    @property
    def dbt_select_args(self) -> tuple[str, ...]:
        return tuple(self.dbt_select.split())


def _fdic_recon(dataset: str) -> ReconcileDatasetSpec:
    table = f"fdic_{dataset}"
    return ReconcileDatasetSpec(
        dataset=dataset,
        bronze_table=table,
        silver_table=table,
        quarantine_table=table,
    )


def _fdic_sla(dataset: str) -> SlaDatasetSpec:
    return SlaDatasetSpec(
        contract_name=f"fdic_{dataset}",
        basis=SLA_BASIS_LAST_LOAD,
        manifest_dataset=dataset,
    )


FDIC_DOMAIN = DomainSpec(
    name="fdic",
    ingest_commands=("fdic",),
    dbt_select="staging.fdic+",
    gold_tables=(
        GoldTable(SCHEMA_MARTS, "fct_bank_quarter"),
        GoldTable(SCHEMA_MARTS, "fct_bank_solvency"),
        GoldTable(SCHEMA_MARTS, "dim_institution"),
        GoldTable(SCHEMA_MARTS, "fct_bank_failure"),
        GoldTable(SCHEMA_MARTS, "fct_county_bank_deposits"),
        GoldTable(SCHEMA_MARTS, "agg_banking_quarter"),
        GoldTable(SCHEMA_MARTS, "agg_banking_state_quarter"),
        GoldTable(SCHEMA_MARTS, "agg_banking_size_quarter"),
        GoldTable(SCHEMA_DS, "bank_failure_features"),
        GoldTable(SCHEMA_DS, "bank_failure_features_macro"),
    ),
    reconcile_datasets=(
        _fdic_recon("financials"),
        _fdic_recon("securities"),
        _fdic_recon("institutions"),
        _fdic_recon("history"),
        _fdic_recon("failures"),
        _fdic_recon("branches"),
    ),
    sla_datasets=(
        _fdic_sla("financials"),
        _fdic_sla("securities"),
        _fdic_sla("institutions"),
        _fdic_sla("history"),
        _fdic_sla("failures"),
        _fdic_sla("branches"),
    ),
)

MACRO_DOMAIN = DomainSpec(
    name="macro",
    ingest_commands=("treasury", "ecb"),
    dbt_select="staging.macro+",
    gold_tables=(
        GoldTable(SCHEMA_MARTS, "fct_fx_daily"),
        GoldTable(SCHEMA_MARTS, "fct_public_debt_daily"),
        GoldTable(SCHEMA_MARTS, "fct_treasury_cash_daily"),
        GoldTable(SCHEMA_MARTS, "fct_yield_curve_daily"),
        GoldTable(SCHEMA_DS, "macro_daily"),
        GoldTable(SCHEMA_DS, "bank_failure_features_macro"),
    ),
    reconcile_datasets=(
        ReconcileDatasetSpec(
            dataset="dts_operating_cash",
            bronze_table="treasury_dts_operating_cash",
            silver_table="treasury_dts_operating_cash",
            quarantine_table="treasury_dts_operating_cash",
        ),
        ReconcileDatasetSpec(
            dataset="dts_deposits_withdrawals",
            bronze_table="treasury_dts_deposits_withdrawals",
            silver_table="treasury_dts_flows",
            quarantine_table="treasury_dts_flows",
        ),
        ReconcileDatasetSpec(
            dataset="dts_debt_subject_to_limit",
            bronze_table="treasury_dts_debt_subject_to_limit",
            silver_table="treasury_dts_debt",
            quarantine_table="treasury_dts_debt",
        ),
        ReconcileDatasetSpec(
            dataset="debt_to_penny",
            bronze_table="treasury_debt_to_penny",
            silver_table="treasury_debt_to_penny",
            quarantine_table="treasury_debt_to_penny",
        ),
        ReconcileDatasetSpec(
            dataset="yield_curve",
            bronze_table="treasury_yield_curve",
            silver_table="treasury_yield_curve",
            quarantine_table="treasury_yield_curve",
            check_processed=False,
            default_note=YIELD_CURVE_RECON_NOTE,
        ),
        ReconcileDatasetSpec(
            dataset="fx_daily",
            bronze_table="ecb_fx_daily",
            silver_table="ecb_fx_daily",
            quarantine_table="ecb_fx_daily",
        ),
    ),
    sla_datasets=(
        SlaDatasetSpec(
            contract_name="treasury_dts_operating_cash",
            basis=SLA_BASIS_DATA_DATE,
            table_schema=SCHEMA_SILVER,
            table_name="treasury_dts_operating_cash",
            column_name="record_date",
        ),
        SlaDatasetSpec(
            contract_name="treasury_dts_flows",
            basis=SLA_BASIS_DATA_DATE,
            table_schema=SCHEMA_SILVER,
            table_name="treasury_dts_flows",
            column_name="record_date",
        ),
        SlaDatasetSpec(
            contract_name="treasury_dts_debt",
            basis=SLA_BASIS_DATA_DATE,
            table_schema=SCHEMA_SILVER,
            table_name="treasury_dts_debt",
            column_name="record_date",
        ),
        SlaDatasetSpec(
            contract_name="treasury_debt_to_penny",
            basis=SLA_BASIS_DATA_DATE,
            table_schema=SCHEMA_SILVER,
            table_name="treasury_debt_to_penny",
            column_name="record_date",
        ),
        SlaDatasetSpec(
            contract_name="treasury_yield_curve",
            basis=SLA_BASIS_DATA_DATE,
            table_schema=SCHEMA_SILVER,
            table_name="treasury_yield_curve",
            column_name="curve_date",
        ),
        SlaDatasetSpec(
            contract_name="ecb_fx_daily",
            basis=SLA_BASIS_DATA_DATE,
            table_schema=SCHEMA_SILVER,
            table_name="ecb_fx_daily",
            column_name="rate_date",
        ),
    ),
)

SEC_DOMAIN = DomainSpec(
    name="sec",
    ingest_commands=("sec",),
    dbt_select="sec_core_concepts staging.sec+",
    gold_tables=(
        GoldTable(SCHEMA_MARTS, "dim_company"),
        GoldTable(SCHEMA_MARTS, "fct_financial_fact"),
        GoldTable(SCHEMA_MARTS, "agg_company_annual"),
        GoldTable(SCHEMA_MARTS, "agg_sec_restatement_year"),
        GoldTable(SCHEMA_DS, "company_fundamentals_pit"),
        GoldTable(SCHEMA_DS, "annual_report_signs"),
    ),
    reconcile_datasets=(
        ReconcileDatasetSpec(
            dataset="submissions",
            bronze_table="sec_submissions",
            silver_table="sec_submissions",
            quarantine_table="sec_submissions",
        ),
        ReconcileDatasetSpec(
            dataset="nonreliance",
            bronze_table="sec_nonreliance",
            silver_table="sec_nonreliance",
            quarantine_table="sec_nonreliance",
        ),
        ReconcileDatasetSpec(
            dataset="companyfacts",
            bronze_table="sec_companyfacts",
            silver_table="sec_facts",
            quarantine_table="sec_facts",
            accountable_schema=SCHEMA_STAGING,
            accountable_table=SEC_CURATED_STAGING_TABLE,
            default_note=COMPANYFACTS_RECON_NOTE,
        ),
    ),
    sla_datasets=(
        SlaDatasetSpec(
            contract_name="sec_facts",
            basis=SLA_BASIS_LAST_LOAD,
            manifest_dataset="companyfacts",
        ),
        SlaDatasetSpec(
            contract_name="sec_submissions",
            basis=SLA_BASIS_LAST_LOAD,
            manifest_dataset="submissions",
        ),
        SlaDatasetSpec(
            contract_name="sec_nonreliance",
            basis=SLA_BASIS_LAST_LOAD,
            manifest_dataset="nonreliance",
        ),
    ),
)

CRYPTO_DOMAIN = DomainSpec(
    name="crypto",
    ingest_commands=(),
    dbt_select="tag:stream",
    gold_tables=(
        GoldTable(SCHEMA_MARTS, CRYPTO_MART_TABLE),
        GoldTable(SCHEMA_DS, "crypto_bars_1m"),
        GoldTable(SCHEMA_DS, "crypto_realized_vol"),
    ),
    reconcile_datasets=(),
    sla_datasets=(
        SlaDatasetSpec(
            contract_name="coinbase_trades",
            basis=SLA_BASIS_INGESTED_AT,
            table_schema=SCHEMA_STREAM,
            table_name=STREAM_TRADES_TABLE,
            column_name="ingested_at",
        ),
    ),
    is_streaming=True,
)

DOMAINS: dict[str, DomainSpec] = {
    d.name: d for d in (FDIC_DOMAIN, MACRO_DOMAIN, SEC_DOMAIN, CRYPTO_DOMAIN)
}

ALL_GOLD_TABLES: tuple[GoldTable, ...] = tuple(
    dict.fromkeys(gold for domain in DOMAINS.values() for gold in domain.gold_tables)
)



def other_owners(gold: GoldTable, domain: str) -> tuple[str, ...]:
    """Other domains that also build `gold`, so its content depends on their data too."""
    return tuple(d.name for d in DOMAINS.values() if d.name != domain and gold in d.gold_tables)


KNOWN_MANIFEST_DATASETS: frozenset[str] = frozenset(
    {spec.dataset for domain in DOMAINS.values() for spec in domain.reconcile_datasets}
    | {
        spec.manifest_dataset
        for domain in DOMAINS.values()
        for spec in domain.sla_datasets
        if spec.manifest_dataset is not None
    }
)


def get_domain(name: str) -> DomainSpec:
    """Return the `DomainSpec` for `name`, raising KeyError when unknown."""
    try:
        return DOMAINS[name]
    except KeyError:
        raise KeyError(f"unknown domain {name!r}; available: {sorted(DOMAINS)}") from None
