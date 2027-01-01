"""The scoring rules fixed on 2026-12-30: every failure counts, edited files are refused, no early verdict."""

from __future__ import annotations

import json
from datetime import date

import pandas as pd
import pytest

from ledgerflow.watch import seal, track

AS_OF = date(2026, 12, 29)
CLOSED = date(2028, 2, 1)


def banks(n: int = 200) -> pd.DataFrame:
    """Rank and certificate go together; equity is lowest and bad assets highest at the other end."""
    return pd.DataFrame(
        {
            "rank": range(1, n + 1),
            "name": [f"OPERATING BANK {i}" for i in range(1, n + 1)],
            "state": "TX",
            "fdic_cert": range(1, n + 1),
            "chance_of_failing_within_12_months_pct": 1.0,
            "equity_to_assets_pct": [10.0 + n - i for i in range(n)],
            "bad_assets_to_assets_pct": [0.1 * i for i in range(n)],
            "flagged_by_hidden_loss_check": [i == 149 for i in range(n)],
        }
    )


def failures(*rows: tuple[int, str, str]) -> pd.DataFrame:
    return pd.DataFrame(
        [{"cert": c, "name": f"FAILED {c}", "faildate": pd.Timestamp(d), "restype": t} for c, d, t in rows],
        columns=["cert", "name", "faildate", "restype"],
    )


def test_each_failure_lands_in_the_right_place() -> None:
    f = failures(
        (3, "2027-03-01", "FAILURE"),
        (60, "2027-04-01", "FAILURE"),
        (150, "2027-05-01", "FAILURE"),  # rank 150, flagged by the hidden-loss check
        (190, "2027-06-01", "FAILURE"),
        (9999, "2027-07-01", "FAILURE"),
    )
    q = track.score_quarter(banks(), f, AS_OF, CLOSED)
    assert {b.cert: b.result for b in q.failed} == {
        3: "review", 60: "monitor", 150: "review", 190: "not listed", 9999: "not scored",
    }
    assert q.caught == 2 and q.banks_to_review == 26
    by_cert = {b.cert: b for b in q.failed}
    assert by_cert[190].in_lowest_equity_25 and by_cert[190].in_most_bad_assets_25
    assert not by_cert[150].in_model_top_25  # the comparison leaves the hidden-loss check out


def test_window_edges_and_record_type() -> None:
    f = failures(
        (1, "2026-12-29", "FAILURE"),  # the day of the list itself
        (2, "2026-12-30", "FAILURE"),
        (3, "2027-12-29", "FAILURE"),  # day 365
        (4, "2027-12-30", "FAILURE"),
        (5, "2027-06-01", "ASSISTANCE"),
    )
    assert [b.cert for b in track.score_quarter(banks(), f, AS_OF, CLOSED).failed] == [2, 3]


@pytest.mark.parametrize(("known", "status"), [("2027-12-29", "open"), ("2028-01-28", "open"), ("2028-01-29", "final")])
def test_a_quarter_is_final_only_after_the_failures_had_time_to_arrive(known: str, status: str) -> None:
    q = track.score_quarter(banks(), failures(), AS_OF, date.fromisoformat(known))
    assert q.status == status
    assert ("not a result" in track.render([q], [])) is (status == "open")


def test_a_list_sealed_before_its_day_says_that_counting_has_not_started() -> None:
    page = track.render([track.score_quarter(banks(), failures(), AS_OF, date(2026, 11, 20))], [])
    assert "Not started. Failures count after 2026-12-29 and until 2027-12-29." in page


def test_expected_range_matches_the_binomial() -> None:
    assert track.expected_range([0.5] * 10) == (2, 8)
    assert track.expected_range([0.0] * 10) == (0, 0)
    assert track.expected_range([1.0] * 3) == (3, 3)


def test_few_failures_never_support_a_conclusion_and_a_tie_favours_the_simple_ratio() -> None:
    few = track.score_quarter(banks(), failures((1, "2027-03-01", "FAILURE")), AS_OF, CLOSED)
    assert track.summarize([few])["conclusion"].startswith("No conclusion yet")
    everywhere = banks().assign(equity_to_assets_pct=[float(i) for i in range(1, 201)],
                                bad_assets_to_assets_pct=[float(200 - i) for i in range(200)])
    many = failures(*((c, "2027-03-01", "FAILURE") for c in range(1, 26)))
    assert "simple ratio" in track.summarize([track.score_quarter(everywhere, many, AS_OF, CLOSED)])["conclusion"]
    open_quarter = track.score_quarter(everywhere, many, AS_OF, date(2027, 6, 1))
    assert track.summarize([open_quarter])["conclusion"].startswith("No conclusion yet")


def test_a_bank_that_failed_in_two_windows_counts_once() -> None:
    f = failures((60, "2027-09-01", "FAILURE"))
    first = track.score_quarter(banks(), f, AS_OF, CLOSED)
    later = banks().assign(rank=[60 if i == 1 else 1 if i == 60 else i for i in range(1, 201)])
    second = track.score_quarter(later, f, date(2027, 3, 31), date(2028, 6, 1))
    assert track.summarize([first, second])["all_quarters"] == {
        "failed_banks": 1, "caught": 1, "model_top_25": 1, "lowest_equity_25": 0, "most_bad_assets_25": 0,
    }


@pytest.fixture
def sealed(tmp_path):
    lists, public = tmp_path / "lists", tmp_path / "public"
    lists.mkdir()
    watchlist, table = lists / "watchlist_2026-12-29.csv", lists / "all_banks_2026-12-29.csv"
    watchlist.write_text("cert\n1\n", encoding="utf-8")
    banks().to_csv(table, index=False, lineterminator="\n")
    assert seal.seal_forecast(watchlist, public, {"as_of_date": "2026-12-29"})
    return lists, public, watchlist, table


def test_only_unchanged_sealed_files_are_scored(sealed) -> None:
    lists, public, watchlist, table = sealed
    f = failures((3, "2027-03-01", "FAILURE"))
    _, problems = track.score_sealed(lists, public, f, CLOSED)
    assert "never sealed" in problems[0]
    assert seal.seal_all_banks(table, watchlist, public, "2026-12-29", "2026-12-30T00:00:00+00:00")
    assert not seal.seal_all_banks(table, watchlist, public, "2026-12-29", "2027-01-01T00:00:00+00:00")
    quarters, problems = track.score_sealed(lists, public, f, CLOSED)
    assert len(quarters) == 1 and not problems

    data, page = track.write_public(public, quarters, problems)
    for text in (data.read_text(encoding="utf-8"), page.read_text(encoding="utf-8")):
        assert "FAILED 3" in text and "OPERATING BANK" not in text
    assert json.loads(data.read_text(encoding="utf-8"))["quarters"][0]["caught"] == 1

    table.write_text(table.read_text(encoding="utf-8").replace("OPERATING BANK 7,", "OPERATING BANK 8,"), encoding="utf-8")
    assert "differs from its published fingerprint" in track.score_sealed(lists, public, f, CLOSED)[1][0]
    table.unlink()
    assert "missing" in track.score_sealed(lists, public, f, CLOSED)[1][0]


def test_the_table_is_not_sealed_next_to_an_edited_watchlist(sealed) -> None:
    _, public, watchlist, table = sealed
    watchlist.write_text("cert\n2\n", encoding="utf-8")
    assert not seal.seal_all_banks(table, watchlist, public, "2026-12-29", "2026-12-30T00:00:00+00:00")


def test_a_sealed_quarter_survives_a_later_run_that_replaces_the_working_files(sealed) -> None:
    lists, public, watchlist, table = sealed
    seal.seal_all_banks(table, watchlist, public, "2026-12-29", "2026-12-30T00:00:00+00:00")
    assert len(seal.keep_sealed_copies(lists, public)) == 2
    watchlist.write_text("cert\n77\n", encoding="utf-8")
    table.write_text("changed", encoding="utf-8")
    assert seal.keep_sealed_copies(lists, public) == []  # the copies stay, and changed files are never copied
    quarters, problems = track.score_sealed(lists, public, failures((3, "2027-03-01", "FAILURE")), CLOSED)
    assert not problems and quarters[0].caught == 1


def test_a_failed_bank_waits_until_every_list_that_could_catch_it_is_final() -> None:
    f = failures((60, "2027-09-01", "FAILURE"))
    known = date(2028, 2, 1)
    first = track.score_quarter(banks(), f, AS_OF, known)
    later = banks().assign(rank=[60 if i == 1 else 1 if i == 60 else i for i in range(1, 201)])
    second = track.score_quarter(later, f, date(2027, 6, 30), known)
    assert (first.status, second.status) == ("final", "open")
    assert track.summarize([first, second])["final_quarters"]["failed_banks"] == 0
    assert track.summarize([first, second])["all_quarters"]["caught"] == 1
