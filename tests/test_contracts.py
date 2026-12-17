from dataclasses import replace

import pytest

from ledgerflow.contracts import CONTRACTS, Column, Rule, get_contract, render_data_dictionary
from ledgerflow.contracts.__main__ import check, write

BASE = get_contract("fdic_financials_core")


def with_columns(*cols):
    return replace(BASE, columns=tuple(cols))


def test_registry_contract_is_valid():
    assert all(c.validate() == [] for c in CONTRACTS.values())


def test_get_contract_unknown_lists_available():
    with pytest.raises(KeyError, match="fdic_financials_core"):
        get_contract("nope")


def test_duplicate_column():
    c = with_columns(*BASE.columns, BASE.columns[0])
    assert any("duplicate column" in p for p in c.validate())


def test_missing_pk_column():
    c = replace(BASE, primary_key=("CERT", "MISSING"))
    assert any("does not exist" in p for p in c.validate())


def test_nullable_pk():
    cols = tuple(replace(col, nullable=True) if col.name == "CERT" else col for col in BASE.columns)
    assert any("must not be nullable" in p for p in with_columns(*cols).validate())


def test_rule_on_unknown_column():
    c = replace(BASE, rules=BASE.rules + (Rule("r_x", "x", "NOPE", "not_null"),))
    assert any("unknown column" in p for p in c.validate())


def test_duplicate_rule_id():
    c = replace(BASE, rules=BASE.rules + (BASE.rules[0],))
    assert any("duplicate rule id" in p for p in c.validate())


def test_double_money_column():
    bad = Column("X", "double", True, "x", unit="USD thousands")
    assert any("floating point" in p for p in with_columns(*BASE.columns, bad).validate())


def test_money_dollar_word_with_string_type():
    bad = Column("X", "string", True, "x", unit="dollars")
    assert any("money column" in p for p in with_columns(*BASE.columns, bad).validate())


def test_non_money_double_allowed():
    ok = Column("R", "double", True, "ratio", unit="percent")
    assert with_columns(*BASE.columns, ok).validate() == []


@pytest.mark.parametrize("t", ["decimal(0,0)", "decimal(39,0)", "decimal(5,6)", "decimal(a,b)", "float"])
def test_bad_logical_type(t):
    with pytest.raises(ValueError):
        Column("X", t, True, "x")


def test_bad_valid_range():
    bad = Column("X", "int", True, "x", valid_from="2020-01-01", valid_to="2010-01-01")
    assert any("valid_from" in p for p in with_columns(*BASE.columns, bad).validate())


def test_bad_valid_date_format():
    with pytest.raises(ValueError):
        Column("X", "int", True, "x", valid_from="20200101")


def test_bad_sensitivity():
    with pytest.raises(ValueError):
        Column("X", "int", True, "x", sensitivity="secret")


def test_bad_rule_kind_and_severity():
    with pytest.raises(ValueError):
        Rule("r", "d", "CERT", "unknown")
    with pytest.raises(ValueError):
        Rule("r", "d", "CERT", "not_null", severity="fatal")


def test_dictionary_deterministic_and_complete():
    first = render_data_dictionary(CONTRACTS.values())
    assert first == render_data_dictionary(reversed(list(CONTRACTS.values())))
    for col in BASE.columns:
        assert f"| {col.name} |" in first
    for rule in BASE.rules:
        assert rule.rule_id in first
    for inv in BASE.invariants:
        assert inv.invariant_id in first


def test_check_detects_drift(tmp_path):
    path = tmp_path / "DICT.md"
    assert any("does not exist" in r for r in check(path))
    write(path)
    assert check(path) == []
    path.write_text(path.read_text(encoding="utf-8") + "drift\n", encoding="utf-8")
    assert any("out of date" in r for r in check(path))
