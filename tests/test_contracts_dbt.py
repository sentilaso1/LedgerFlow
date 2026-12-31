from dataclasses import replace

import pytest

from ledgerflow.contracts import CONTRACTS, Column, Rule, get_contract
from ledgerflow.contracts.__main__ import check, write
from ledgerflow.contracts.dbt_gen import render_macros

FIN = get_contract("fdic_financials")


def minimal(columns, rules, pk=("a",)):
    return replace(FIN, columns=tuple(columns), rules=tuple(rules), primary_key=pk, invariants=())


def test_every_contract_is_valid():
    for name, contract in CONTRACTS.items():
        assert contract.validate() == [], name


def test_generator_is_deterministic_and_marked():
    for contract in CONTRACTS.values():
        text = render_macros(contract)
        assert text == render_macros(contract)
        assert text.startswith("{# GENERATED")
        for macro in ("typed_columns", "dq_reason", "columns", "dedup_key", "row_key"):
            assert f"macro contract_{contract.name}_{macro}(" in text


def test_dq_reason_follows_declared_rule_order():
    text = render_macros(FIN)
    ids = [r.rule_id for r in FIN.rules if r.severity == "reject"]
    positions = [text.index(f"then '{rid}'") for rid in ids]
    assert positions == sorted(positions)


def test_source_mapping_and_casts():
    text = render_macros(FIN)
    assert 'trim("depunins")' in text
    assert "as decimal(20,0)" in text and "as decimal(24,10)" in text
    assert "date_parse(" in text and "'%Y%m%d'" in text


def test_money_is_never_double_in_generated_sql():
    assert "as double" not in render_macros(FIN)


def test_decimal_scale_zero_rejects_fractions():
    text = render_macros(FIN)
    assert r"^[+-]?\d+(\.0+)?$" in text


def test_history_timestamp_format_maps_to_trino():
    assert "'%Y-%m-%dT%H:%i:%s'" in render_macros(get_contract("fdic_history"))


def test_unpadded_date_format_has_shape_guard():
    text = render_macros(get_contract("fdic_failures"))
    assert r"^\d{1,2}/\d{1,2}/\d{4}$" in text


def test_warn_rule_goes_to_warnings_not_rejects():
    text = render_macros(FIN)
    reason = text.split("macro contract_fdic_financials_dq_reason")[1].split("endmacro")[0]
    warnings = text.split("macro contract_fdic_financials_dq_warnings")[1].split("endmacro")[0]
    assert "balance_sheet_gap" not in reason
    assert "abs(asset - liab - coalesce(eqtot, 0)) <= 10" in warnings and "'balance_sheet_gap'" in warnings


def test_no_warn_rules_means_null_warnings():
    text = render_macros(get_contract("fdic_failures"))
    assert "cast(null as varchar)" in text


def test_derived_column_has_no_source_and_no_cast_rule():
    gap = next(c for c in FIN.columns if c.name == "balance_gap")
    assert gap.derived and gap.logical_type == "decimal(20,0)"
    assert "balance_gap_castable" not in {r.rule_id for r in FIN.rules}
    text = render_macros(FIN)
    assert 'trim("balance_gap")' not in text
    assert 'as decimal(20,0)) as "balance_gap"' in text


def test_string_literals_are_escaped():
    c = minimal(
        [Column("a", "string", False, "a")],
        [Rule("a_set", "d", "a", "in_set", {"values": ["O'Brien"]})],
    )
    assert "'O''Brien'" in render_macros(c)


def test_range_min_and_max():
    c = minimal(
        [Column("a", "int", False, "a")],
        [Rule("a_range", "d", "a", "range", {"min": 1, "max": 9})],
    )
    assert '"a" < 1 or "a" > 9' in render_macros(c)


def test_regex_rule():
    c = minimal([Column("a", "string", False, "a")], [Rule("a_re", "d", "a", "regex", {"pattern": "^x$"})])
    assert "not regexp_like(\"a\", '^x$')" in render_macros(c)


@pytest.mark.parametrize(
    "column,rule,message",
    [
        (Column("a", "int", False, "a"), Rule("r", "d", "a", "date_format", {"format": "%Y%m%d"}), "date column"),
        (Column("a", "date", False, "a"), Rule("r", "d", "a", "date_format", {"format": "%d.%m"}), "format must"),
        (Column("a", "string", False, "a"), Rule("r", "d", "a", "castable"), "pointless"),
        (Column("a", "int", False, "a"), Rule("r", "d", "a", "expression"), "params.sql"),
        (Column("a", "int", False, "a"), Rule("r", "d", "a", "range", {}), "params.min"),
        (Column("a", "string", False, "a"), Rule("r", "d", "a", "in_set", {"values": []}), "non-empty"),
        (Column("a", "string", False, "a"), Rule("r", "d", "a", "regex"), "params.pattern"),
    ],
)
def test_rule_param_validation(column, rule, message):
    assert any(message in p for p in minimal([column], [rule]).validate())


def test_date_column_requires_format_rule():
    problems = minimal([Column("a", "date", False, "a")], []).validate()
    assert any("needs a date_format rule" in p for p in problems)


def test_duplicate_source_field():
    c = minimal([Column("a", "int", False, "a"), Column("b", "int", True, "b", source="A")], [])
    assert any("duplicate source field" in p for p in c.validate())


def test_column_source_defaults():
    assert Column("eq", "int", True, "x").bronze_column == "eq"
    assert Column("depuninsured", "int", True, "x", source="DEPUNINS").bronze_column == "depunins"


def test_check_detects_macro_drift(tmp_path):
    doc, macros = tmp_path / "D.md", tmp_path / "macros"
    assert any("does not exist" in r for r in check(doc, macros))
    write(doc, macros)
    assert check(doc, macros) == []
    target = macros / "contract_fdic_failures.sql"
    target.write_text(target.read_text(encoding="utf-8") + "-- drift\n", encoding="utf-8")
    assert any("out of date" in r for r in check(doc, macros))
    (macros / "contract_gone.sql").write_text("x", encoding="utf-8")
    assert any("has no contract" in r for r in check(doc, macros))


def test_checked_in_generated_files_in_sync():
    assert check() == []


def test_null_tokens_turn_fiscal_text_null_into_sql_null():
    flows = render_macros(get_contract("treasury_dts_flows"))
    assert "nullif(nullif(trim(\"transaction_today_amt\"), ''), 'null')" in flows
    # contracts without null tokens keep the plain empty-string handling
    assert "'null'" not in render_macros(FIN)


def test_treasury_amounts_are_decimal_with_a_unit():
    for name in ("treasury_dts_operating_cash", "treasury_dts_flows", "treasury_dts_debt"):
        amounts = [c for c in get_contract(name).columns if c.logical_type.startswith("decimal(")]
        assert amounts and all(c.unit == "USD millions" for c in amounts), name
    penny = get_contract("treasury_debt_to_penny")
    assert {c.logical_type for c in penny.columns if c.unit} == {"decimal(20,2)"}


def test_yield_and_fx_rules():
    yields = render_macros(get_contract("treasury_yield_curve"))
    assert '"yield_pct" < -5 or "yield_pct" > 25' in yields
    assert "'%m/%d/%Y'" in yields
    fx = render_macros(get_contract("ecb_fx_daily"))
    assert "coalesce(not (rate_per_eur > 0), false)" in fx
    assert 'trim("time_period")' in fx and 'trim("obs_value")' in fx


def test_dictionary_documents_null_tokens_only_where_declared():
    from ledgerflow.contracts import render_data_dictionary

    text = render_data_dictionary([get_contract("treasury_dts_flows"), FIN])
    assert text.count("Null tokens:") == 1


SEC = get_contract("sec_facts")


def test_sec_facts_maps_source_fields_and_types():
    sql = render_macros(SEC)
    # the JSON fields start / end / val are SQL-hostile names; silver names differ from bronze
    assert 'trim("start")' in sql and 'as "period_start"' in sql
    assert 'trim("end")' in sql and 'as "period_end"' in sql
    assert 'try_cast(nullif(trim("val"), \'\') as decimal(38,6)) as "value"' in sql
    value = next(c for c in SEC.columns if c.name == "value")
    assert value.is_money and value.logical_type == "decimal(38,6)"


def test_sec_facts_instant_period_start_may_be_null_but_dedup_key_keeps_it():
    assert "period_start" in SEC.primary_key and "period_start" in SEC.nullable_key
    assert SEC.validate() == []
    assert '"period_start"' in render_macros(SEC).split("contract_sec_facts_dedup_key")[1]


def test_sec_facts_reject_reasons_cover_the_declared_quarantine_reasons():
    reasons = {r.rule_id for r in SEC.rules if r.severity == "reject"}
    assert {"filed_format", "period_end_format", "value_castable", "accn_format"} <= reasons
    sql = render_macros(SEC)
    assert "'accn_format'" in sql and r"^\d{10}-\d{2}-\d{6}$" in sql


def test_sec_facts_derived_duration_has_no_source():
    duration = next(c for c in SEC.columns if c.name == "duration_days")
    assert duration.derived and "date_diff('day', period_start, period_end)" in render_macros(SEC)


def test_nullable_key_must_be_part_of_the_primary_key():
    bad = replace(SEC, nullable_key=("fy",))
    assert any("not in the primary key" in p for p in bad.validate())


def test_nullable_primary_key_still_rejected_without_the_declaration():
    bad = replace(SEC, nullable_key=())
    assert any("period_start" in p and "must not be nullable" in p for p in bad.validate())


def test_sec_submissions_contract():
    sub = get_contract("sec_submissions")
    assert sub.primary_key == ("cik",) and sub.validate() == []
    assert {r.rule_id for r in sub.rules if r.severity == "warn"} == {"sic_format", "fiscal_year_end_format"}


def test_fdic_securities_contract_and_macros():
    sec_fdic = get_contract("fdic_securities")
    assert sec_fdic.validate() == []
    assert sec_fdic.primary_key == ("cert", "repdte")
    assert [c.name for c in sec_fdic.columns] == [
        "cert",
        "repdte",
        "sc",
        "scaf",
        "scaa",
        "schf",
        "scha",
        "schtmres",
        "sceqfv",
        "bro",
    ]
    money = [c for c in sec_fdic.columns if c.name not in ("cert", "repdte")]
    assert all(c.logical_type == "decimal(20,0)" and c.unit == "USD thousands" and c.nullable for c in money)
    assert "thrift" in sec_fdic.description.lower()
    assert {inv.invariant_id for inv in sec_fdic.invariants} == {
        "securities_components_tie",
        "row_count_reconciliation",
    }
    sql = render_macros(sec_fdic)
    assert "as double" not in sql
    assert "'repdte_format'" in sql and "'cert_not_null'" in sql and "'repdte_not_null'" in sql
    assert "cast(null as varchar)" in sql


def test_fdic_branches_contract_and_macros():
    branches = get_contract("fdic_branches")
    assert branches.validate() == []
    assert branches.domain == "banking"
    assert branches.source.url == "https://api.fdic.gov/banks/sod"
    assert branches.grain == "One row per branch (CERT, BRNUM) per year (June 30)."
    assert branches.primary_key == ("id",)
    assert branches.owner == "data-platform"
    assert branches.freshness_sla_hours == 24 * 400
    assert [c.name for c in branches.columns] == [
        "id",
        "cert",
        "year",
        "brnum",
        "uninumbr",
        "namefull",
        "namebr",
        "citybr",
        "stalpbr",
        "county_fips",
        "cntynamb",
        "zipbr",
        "brsertyp",
        "bkmo",
        "depsumbr",
        "depsum",
        "asset",
        "rssdid",
        "rssdhcr",
        "namehcr",
        "sims_latitude",
        "sims_longitude",
    ]
    not_null_cols = [c.name for c in branches.columns if not c.nullable]
    assert not_null_cols == ["id", "cert", "year", "brnum", "county_fips", "depsumbr"]
    money = [c for c in branches.columns if c.name in ("depsumbr", "depsum", "asset")]
    assert all(c.logical_type == "decimal(20,0)" and c.unit == "USD thousands" for c in money)
    coords = [c for c in branches.columns if c.name in ("sims_latitude", "sims_longitude")]
    assert all(c.logical_type == "double" and c.nullable and c.unit is None for c in coords)
    assert [inv.invariant_id for inv in branches.invariants] == ["row_count_reconciliation"]

    keys = list(CONTRACTS)
    assert keys[keys.index("fdic_failures") + 1] == "fdic_branches"

    sql = render_macros(branches)
    assert 'trim("stcntybr")' in sql and 'as "county_fips"' in sql
    assert '"depsumbr" < 0' in sql and "'depsumbr_non_negative'" in sql
    assert "cast(null as varchar)" in sql

