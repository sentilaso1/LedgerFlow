from __future__ import annotations

from pathlib import Path

import pytest

from ledgerflow.contracts import CONTRACTS
from ledgerflow.ops.domains import (
    ALL_GOLD_TABLES,
    DOMAINS,
    ICEBERG_SCHEMAS,
    SCHEMA_DS,
    SCHEMA_MARTS,
    GoldTable,
    check_ident,
    get_domain,
)
from ledgerflow.ops.store import OPS_DDL_STATEMENTS, resolve_ops_dsn
from ledgerflow.ops.warehouse import (
    create_published_schema_sql,
    current_snapshot_sql,
    expire_snapshots_sql,
    load_trino_settings,
    manifest_totals_sql,
    optimize_table_sql,
    published_view_sql,
    snapshot_count_sql,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DBT_MODELS = REPO_ROOT / "dbt" / "models"


def test_domains_match_specification():
    assert list(DOMAINS) == ["fdic", "macro", "sec", "crypto"]

    fdic = get_domain("fdic")
    assert fdic.ingest_commands == ("fdic",)
    assert fdic.dbt_select == "staging.fdic+"
    assert [g.qualified_name for g in fdic.gold_tables] == [
        "marts.fct_bank_quarter",
        "marts.fct_bank_solvency",
        "marts.dim_institution",
        "marts.fct_bank_failure",
        "marts.fct_county_bank_deposits",
        "marts.agg_banking_quarter",
        "marts.agg_banking_state_quarter",
        "marts.agg_banking_size_quarter",
        "ds.bank_failure_features",
        "ds.bank_failure_features_macro",
    ]
    assert [r.dataset for r in fdic.reconcile_datasets] == [
        "financials",
        "securities",
        "institutions",
        "history",
        "failures",
        "branches",
    ]
    assert [s.contract_name for s in fdic.sla_datasets] == [
        "fdic_financials",
        "fdic_securities",
        "fdic_institutions",
        "fdic_history",
        "fdic_failures",
        "fdic_branches",
    ]

    macro = get_domain("macro")
    assert macro.ingest_commands == ("treasury", "ecb")
    assert macro.dbt_select == "staging.macro+"
    assert [g.qualified_name for g in macro.gold_tables] == [
        "marts.fct_fx_daily",
        "marts.fct_public_debt_daily",
        "marts.fct_treasury_cash_daily",
        "marts.fct_yield_curve_daily",
        "ds.macro_daily",
        "ds.bank_failure_features_macro",
    ]

    sec = get_domain("sec")
    assert sec.ingest_commands == ("sec",)
    assert sec.dbt_select == "sec_core_concepts staging.sec+"
    assert sec.dbt_select_args == ("sec_core_concepts", "staging.sec+")
    assert [g.qualified_name for g in sec.gold_tables] == [
        "marts.dim_company",
        "marts.fct_financial_fact",
        "marts.agg_company_annual",
        "marts.agg_sec_restatement_year",
        "ds.company_fundamentals_pit",
        "ds.annual_report_signs",
    ]

    crypto = get_domain("crypto")
    assert crypto.ingest_commands == ()
    assert crypto.dbt_select == "tag:stream"
    assert crypto.is_streaming is True
    assert [g.qualified_name for g in crypto.gold_tables] == [
        "marts.fct_crypto_trade",
        "ds.crypto_bars_1m",
        "ds.crypto_realized_vol",
    ]


def test_iceberg_schemas_and_gold_deduplication():
    assert ICEBERG_SCHEMAS == (
        "bronze",
        "staging",
        "silver",
        "quarantine",
        "marts",
        "ds",
        "stream",
    )
    # bank_failure_features_macro is shared by fdic and macro; ALL_GOLD_TABLES lists it once.
    assert len(ALL_GOLD_TABLES) == 24
    assert len({g.qualified_name for g in ALL_GOLD_TABLES}) == 24
    assert len({g.name for g in ALL_GOLD_TABLES}) == 24


def test_every_declared_dbt_model_and_contract_exists():
    for gold in ALL_GOLD_TABLES:
        model_path = DBT_MODELS / gold.schema / f"{gold.name}.sql"
        assert model_path.is_file(), f"missing gold model {model_path}"

    for domain in DOMAINS.values():
        for spec in domain.reconcile_datasets:
            silver_path = DBT_MODELS / "silver" / f"{spec.silver_table}.sql"
            assert silver_path.is_file(), f"missing silver model {silver_path}"

            quarantine_file = DBT_MODELS / "quarantine" / f"{spec.quarantine_table}_quarantine.sql"
            assert quarantine_file.is_file(), f"missing quarantine model {quarantine_file}"
            q_text = quarantine_file.read_text(encoding="utf-8")
            assert f"alias='{spec.quarantine_table}'" in q_text

            if spec.accountable_schema == "staging":
                stg_files = list((DBT_MODELS / "staging").rglob(f"{spec.effective_accountable_table}.sql"))
                assert len(stg_files) == 1

    sla_contracts = {
        spec.contract_name for domain in DOMAINS.values() for spec in domain.sla_datasets
    }
    assert sla_contracts == set(CONTRACTS)


def test_identifier_and_domain_validation():
    assert check_ident("fct_bank_quarter") == "fct_bank_quarter"
    for bad in ("", "1bad", "BadCase", "drop table x", "marts.tbl", "tbl;select"):
        with pytest.raises(ValueError):
            check_ident(bad)

    with pytest.raises(ValueError):
        GoldTable("silver", "fdic_financials")

    with pytest.raises(KeyError, match="fdic"):
        get_domain("unknown")


def test_sql_builders_and_env_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    gold = GoldTable(SCHEMA_MARTS, "fct_bank_quarter")
    ds_gold = GoldTable(SCHEMA_DS, "macro_daily")

    assert create_published_schema_sql() == "CREATE SCHEMA IF NOT EXISTS iceberg.published"
    snap_sql = current_snapshot_sql("marts", "fct_bank_quarter")
    assert '"fct_bank_quarter$snapshots"' in snap_sql
    assert '"fct_bank_quarter$refs"' in snap_sql
    assert "r.name = 'main'" in snap_sql
    assert (
        snapshot_count_sql("marts", "fct_bank_quarter", 99)
        == "SELECT count(*) FROM iceberg.marts.fct_bank_quarter FOR VERSION AS OF 99"
    )
    assert (
        published_view_sql(gold, 99)
        == "CREATE OR REPLACE VIEW iceberg.published.fct_bank_quarter AS "
        "SELECT * FROM iceberg.marts.fct_bank_quarter FOR VERSION AS OF 99"
    )
    assert (
        published_view_sql(ds_gold, 42)
        == "CREATE OR REPLACE VIEW iceberg.published.macro_daily AS "
        "SELECT * FROM iceberg.ds.macro_daily FOR VERSION AS OF 42"
    )
    assert (
        optimize_table_sql("stream", "coinbase_trades")
        == "ALTER TABLE iceberg.stream.coinbase_trades EXECUTE optimize"
    )
    assert (
        expire_snapshots_sql("marts", "fct_bank_quarter", 7)
        == "ALTER TABLE iceberg.marts.fct_bank_quarter "
        "EXECUTE expire_snapshots(retention_threshold => '7d')"
    )
    assert "'financials'" in manifest_totals_sql(["financials"])

    with pytest.raises(ValueError):
        expire_snapshots_sql("marts", "fct_bank_quarter", 0)
    with pytest.raises(ValueError):
        manifest_totals_sql(["not_a_dataset"])
    with pytest.raises(ValueError):
        snapshot_count_sql("marts", "fct_bank_quarter", True)  # type: ignore[arg-type]

    assert any("CREATE SCHEMA IF NOT EXISTS ops" in s for s in OPS_DDL_STATEMENTS)
    assert any("ops.current_publications" in s for s in OPS_DDL_STATEMENTS)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "POSTGRES_USER=u1\nPOSTGRES_PASSWORD=p1\nPOSTGRES_PORT=5544\nPOSTGRES_DB=db1\n"
        "DBT_TRINO_HOST=trino.local\nDBT_TRINO_PORT=8090\nDBT_TRINO_USER=analyst\n",
        encoding="utf-8",
    )
    for var in (
        "LEDGERFLOW_OPS_DSN",
        "POSTGRES_USER",
        "POSTGRES_PASSWORD",
        "POSTGRES_HOST",
        "POSTGRES_PORT",
        "POSTGRES_DB",
        "DBT_TRINO_HOST",
        "DBT_TRINO_PORT",
        "DBT_TRINO_USER",
    ):
        monkeypatch.delenv(var, raising=False)

    assert resolve_ops_dsn(env_file) == "postgresql://u1:p1@127.0.0.1:5544/db1"
    trino_cfg = load_trino_settings(env_file)
    assert (trino_cfg.host, trino_cfg.port, trino_cfg.user) == ("trino.local", 8090, "analyst")

    monkeypatch.setenv("LEDGERFLOW_OPS_DSN", "postgresql://override/opsdb")
    assert resolve_ops_dsn(env_file) == "postgresql://override/opsdb"
