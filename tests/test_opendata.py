from __future__ import annotations

from datetime import date, timedelta

import pytest

pd = pytest.importorskip("pandas")
pa = pytest.importorskip("pyarrow")

from ledgerflow.opendata import build, cards, check  # noqa: E402
from ledgerflow.opendata.spec import BANK_QUARTERS, DATASETS  # noqa: E402

DAY = date(2005, 3, 31)


def _quarters(**change) -> pd.DataFrame:
    row = {
        "cert": 1, "as_of_date": DAY, "report_date": DAY - timedelta(days=90), "split": "train",
        "outcome_known": True, "failed_within_12m": True, "failure_date": date(2005, 9, 1),
        "equity_to_assets_pct": 5.0, "tier1_leverage_pct": 4.0, "total_risk_based_capital_pct": None,
    }
    later = {
        **row, "cert": 2, "as_of_date": date(2010, 3, 31), "report_date": date(2009, 12, 31), "split": "test",
        "failed_within_12m": False, "failure_date": None,
    }
    return pd.DataFrame([{**row, **change}, later])


FAILURES = pd.DataFrame([{"cert": 1.0, "type": "FAILURE", "failure_date": date(2005, 9, 1)}])


def test_every_file_has_described_columns_and_a_key() -> None:
    for dataset in DATASETS.values():
        for file in dataset.files:
            names = [column.name for column in file.columns]
            assert len(names) == len(set(names)) and set(file.key) <= set(names)
            assert all(column.description.endswith(".") for column in file.columns)


def test_labels_are_worked_out_again_from_the_failure_list() -> None:
    assert check.check_banks(_quarters(), FAILURES) == []
    assert "1 labels differ" in " ".join(check.check_banks(_quarters(failed_within_12m=False), FAILURES))
    gone = FAILURES.assign(failure_date=date(2005, 3, 1))
    assert "after the bank failed" in " ".join(check.check_banks(_quarters(), gone))
    early = _quarters(outcome_known=False, split="unlabelled")
    assert "before it is known" in " ".join(check.check_banks(early, FAILURES))


def test_a_ratio_that_was_not_reported_is_empty_and_not_zero() -> None:
    assert "not reported" in " ".join(check.check_banks(_quarters(tier1_leverage_pct=0.0), FAILURES))
    assert check.check_banks(_quarters(tier1_leverage_pct=0.0, equity_to_assets_pct=-1.0), FAILURES) == []


def test_an_open_outcome_is_empty_and_not_false() -> None:
    raw = {}
    for column in BANK_QUARTERS.columns:
        raw[column.source] = pa.array([1.0, 2.0])
    raw |= {
        "cert": pa.array([2, 1]), "as_of_date": pa.array([DAY, DAY]), "label_complete": pa.array([False, True]),
        "failed_within_12m": pa.array([False, False]), "assisted_within_12m": pa.array([False, False]),
        "label_faildate": pa.array([DAY, None], pa.date32()),
    }
    table = build.shape(BANK_QUARTERS, pa.table(raw)).to_pydict()
    assert table["cert"] == [1, 2]
    assert table["failed_within_12m"] == [False, None] and table["failure_date"] == [None, None]


def _companies(shown: float = 10.0, day: date = date(2018, 3, 31)) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    fundamentals = pd.DataFrame(
        [{
            "cik": "01", "as_of_date": day, "fy_period_end": date(2017, 12, 31), "balance_sheet_date": date(2017, 12, 31),
            "latest_filed": date(2018, 2, 23), "revenue_fy": shown, "net_income_fy": None, "operating_income_fy": None,
            "operating_cash_flow_fy": None, "eps_diluted_fy": None, "has_implausible_value": False,
        }]
    )
    version = {
        "cik": "01", "metric": "revenue", "concept": "Revenues", "unit": "USD", "period_start": date(2017, 1, 1),
        "period_end": date(2017, 12, 31), "version_no": 1, "value": 10.0, "known_from": date(2018, 2, 23), "known_to": date(2019, 2, 26),
        "form": "10-K",
    }
    corrected = {**version, "version_no": 2, "value": 7.0, "known_from": date(2019, 2, 26), "known_to": None}
    return fundamentals, pd.DataFrame([version, corrected]), pd.DataFrame([{"cik": "01"}])


def test_a_corrected_figure_must_not_appear_before_it_was_filed() -> None:
    assert check.check_companies(*_companies()) == []
    assert "not the known value" in " ".join(check.check_companies(*_companies(shown=7.0)))
    assert check.check_companies(*_companies(shown=7.0, day=date(2019, 2, 28))) == []


def test_a_period_that_ends_after_its_filing_needs_a_flag() -> None:
    fundamentals, versions, companies = _companies()
    fundamentals["balance_sheet_date"] = fundamentals["as_of_date"]
    assert "without a flag" in " ".join(check.check_companies(fundamentals, versions, companies))
    fundamentals["has_implausible_value"] = True
    assert check.check_companies(fundamentals, versions, companies) == []


def test_figures_in_the_wrong_scale_are_marked_and_proxy_statements_refused() -> None:
    fundamentals, versions, companies = _companies()
    assert not any(build.scale_doubtful(pa.Table.from_pandas(versions)).to_pylist())
    versions.loc[1, "value"] = -10_000.0
    assert all(build.scale_doubtful(pa.Table.from_pandas(versions)).to_pylist())
    versions.loc[1, "form"] = "DEF 14A"
    assert "proxy statements" in " ".join(check.check_companies(fundamentals, versions, companies))


def test_a_company_missing_from_the_directory_keeps_its_figures() -> None:
    table = pa.table({"cik": ["01", "03"], "name": ["A", "C"]})
    assert build.keep_companies(table, {"01", "02"}).to_pydict() == {"cik": ["01", "02"], "name": ["A", None]}


def test_the_page_takes_its_numbers_from_the_files() -> None:
    for name, dataset in DATASETS.items():
        manifest = {"built_on": "2027-01-01", "files": [{"name": f.name, "rows": 1234567, "columns": 3, "bytes": 2_500_000} for f in dataset.files]}
        page = cards.body(dataset, (cards.TEXTS / f"{name}.md").read_text(encoding="utf-8"), manifest)
        assert "1,234,567" in page and "{" not in page.replace('dtype={"cik"', "")
        assert all(f"| `{column.name}` |" in page for file in dataset.files for column in file.columns)
        assert cards.kaggle(dataset, page, "someone")["id"] == f"someone/{dataset.slug}"
        assert cards.hugging_face(dataset, page).count("config_name") == len(dataset.files)
