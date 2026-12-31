from __future__ import annotations

import csv
import io
import json
import zipfile
from collections.abc import Iterable
from datetime import date
from pathlib import Path

import pytest

from ledgerflow.ingest.fdic import SourceError
from scripts.experiments import bank_sec_parents as bp


def _zip_bytes(members: dict[str, bytes | str]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, body in members.items():
            raw = body.encode("utf-8") if isinstance(body, str) else body
            zf.writestr(name, raw)
    return buf.getvalue()


def _filer(
    cik: str = "0000000001",
    name: str = "ACME BANCORP INC",
    tax_no: str = "",
    sic: str = "6022",
    names: tuple[str, ...] | None = None,
    states: Iterable[str] = ("CA",),
    reports: tuple[str, ...] = ("2022-03-01",),
) -> bp.Filer:
    actual_names = (name,) if names is None else names
    return bp.Filer(
        cik=cik,
        name=name,
        tax_no=tax_no,
        sic=sic,
        names=actual_names,
        states=frozenset(states),
        reports=reports,
    )


def _company(
    rssd: str = "100",
    name: str = "ACME BANCORP, INC.",
    state: str = "CA",
    tax_no: str = "",
    opened: date = date(1990, 1, 1),
    ended: date = date(9999, 12, 31),
) -> bp.Company:
    return bp.Company(
        rssd=rssd,
        name=name,
        state=state,
        tax_no=tax_no,
        opened=opened,
        ended=ended,
    )


def test_clean_name_abbreviations_and_state_suffixes() -> None:
    assert bp.clean_name("THE FIRST NATIONAL CORPORATION") == "1ST NATL"
    assert bp.clean_name("US BANCORP \\DE\\") == "US BANCORP"
    assert bp.clean_name("U.S. BANCORP \\DE\\") == "US BANCORP"
    assert bp.clean_name("FIRST BANCORP /PR/") == "1ST BANCORP"
    assert bp.clean_name("FIRST BANCORP /PR") == "1ST BANCORP"
    assert bp.clean_name("People's & Co., Incorporated") == "PEOPLES"
    assert bp.clean_name("Silicon Valley Bancshares") == "SILICON VALLEY BANCSHARES"
    assert bp.clean_name("The Corporation, Inc.") == ""
    assert bp.clean_name("   ") == ""


def test_names_agree_true_and_false_cases() -> None:
    # Equal cleaned non-empty names agree even if every word is in COMMON_WORDS or short.
    assert bp.names_agree("FIRST BANCORP", ("FIRST BANCORP /PR/",))
    assert bp.names_agree("U.S. BANCORP", ("US BANCORP \\DE\\",))

    # Shared non-common word of length >= 3 agrees.
    assert bp.names_agree("INDYMAC BANK, F.S.B.", ("INDYMAC BANCORP INC",))
    assert bp.names_agree("SILICON VALLEY BANK", ("SVB FINANCIAL GROUP", "SILICON VALLEY BANCSHARES"))

    # Critical regression: only common word FED is shared -> must be False.
    assert not bp.names_agree("FIRST FED S&L ASSOC", ("INDYMAC FEDERAL BANK",))

    # Only common banking words or <3-character tokens shared -> False.
    assert not bp.names_agree("FIRST NATIONAL BANK", ("CITIZENS FIRST NATIONAL BANCORP",))
    assert not bp.names_agree("AB BANK", ("AB BANCORP",))

    # Empty cleaned names never agree.
    assert not bp.names_agree("THE CORPORATION INC", ("THE INC",))
    assert not bp.names_agree("", ("ACME BANCORP",))


def test_link_company_tax_and_name_rules() -> None:
    # Tax + equal cleaned name -> "tax number and name", zero-filled to 9 digits; found both ways once.
    f_exact = _filer(cik="0000000010", name="REDWOOD BANCORP INC", tax_no="12345678", states=("CA",))
    by_tax, by_name = bp.index_filers([f_exact])
    comp_exact = _company(name="Redwood Bancorporation", state="CA", tax_no="012345678")
    assert bp.link_company(comp_exact, by_tax, by_name) == [
        bp.Link(filer=f_exact, evidence="tax number and name")
    ]

    # Tax + only a shared non-common word -> "tax number".
    f_shared = _filer(cik="0000000011", name="REDWOOD HOLDINGS CORP", tax_no="941112222", states=("NY",))
    by_tax, by_name = bp.index_filers([f_shared])
    comp_shared = _company(name="Redwood Bank, N.A.", state="CA", tax_no="941112222")
    assert bp.link_company(comp_shared, by_tax, by_name) == [
        bp.Link(filer=f_shared, evidence="tax number")
    ]

    # Tax link rejected when names do not agree despite identical tax number.
    f_indy = _filer(cik="0000000012", name="INDYMAC FEDERAL BANK", tax_no="951234567", states=("CA",))
    by_tax, by_name = bp.index_filers([f_indy])
    comp_ff = _company(name="FIRST FED S&L ASSOC", state="CA", tax_no="951234567")
    assert bp.link_company(comp_ff, by_tax, by_name) == []

    # "0" / all-zero / empty tax numbers never link by tax.
    f_zero = _filer(cik="0000000013", name="HARBOR BANCORP", tax_no="000000000", states=("NY",))
    comp_zero = _company(name="HARBOR BANK", state="CA", tax_no="0")
    assert bp.link_company(comp_zero, {"000000000": [f_zero], "0": [f_zero]}, {}) == []

    # Empty cleaned company name never matches.
    f_empty = _filer(cik="0000000014", name="THE CORP", tax_no="991234567", states=("CA",))
    comp_empty = _company(name="THE INC.", state="CA", tax_no="991234567")
    assert bp.link_company(comp_empty, {"991234567": [f_empty]}, {"": [f_empty]}) == []


def test_link_company_name_uniqueness_states_and_ineligible_filers() -> None:
    comp = _company(name="Cascade Financial Corp", state="WA", tax_no="")

    # Two eligible fitting filers in the same state -> rejected.
    f1 = _filer(cik="0000000021", name="CASCADE FINANCIAL CORP", states=("WA",))
    f2 = _filer(cik="0000000022", name="CASCADE FINANCIAL CORPORATION", states=("WA", "DE"))
    by_tax, by_name = bp.index_filers([f1, f2])
    assert bp.link_company(comp, by_tax, by_name) == []

    # Single filer in another state with a distinctive word -> "name, other state".
    f_other = _filer(cik="0000000023", name="CASCADE FINANCIAL CORP", states=("OR",))
    by_tax, by_name = bp.index_filers([f_other])
    assert bp.link_company(comp, by_tax, by_name) == [
        bp.Link(filer=f_other, evidence="name, other state")
    ]

    # Two filers with same cleaned name in different states -> unique WA match succeeds.
    by_tax, by_name = bp.index_filers([f1, f_other])
    assert bp.link_company(comp, by_tax, by_name) == [bp.Link(filer=f1, evidence="name")]

    # Former name match works when present name changed (e.g., merger sub).
    f_former = _filer(
        cik="0000000024",
        name="MAVERICK MERGER SUB 2",
        names=("MAVERICK MERGER SUB 2", "CASCADE FINANCIAL CORP"),
        states=("WA",),
    )
    by_tax, by_name = bp.index_filers([f_former])
    assert bp.link_company(comp, by_tax, by_name) == [bp.Link(filer=f_former, evidence="name")]

    # SIC 6189 securitisation trusts and filers without annual reports are removed BEFORE counting "exactly one".
    f_trust = _filer(cik="0000000025", name="CASCADE FINANCIAL CORP", sic="6189", states=("WA",))
    f_no_10k = _filer(cik="0000000026", name="CASCADE FINANCIAL CORP", states=("WA",), reports=())
    # Pass raw dicts directly as well as index_filers to ensure link_company itself filters them out.
    raw_by_name = {"CASCADE FINL": [f1, f_trust, f_no_10k]}
    assert bp.link_company(comp, {}, raw_by_name) == [bp.Link(filer=f1, evidence="name")]

    # SIC 6189 and reportless filers cannot link by tax either.
    comp_tax = _company(name="Cascade Financial Corp", state="WA", tax_no="911234567")
    f_trust_tax = _filer(
        cik="0000000027",
        name="CASCADE FINANCIAL CORP",
        tax_no="911234567",
        sic="6189",
        states=("WA",),
    )
    f_no_10k_tax = _filer(
        cik="0000000028",
        name="CASCADE FINANCIAL CORP",
        tax_no="911234567",
        states=("WA",),
        reports=(),
    )
    raw_by_tax = {"911234567": [f_trust_tax, f_no_10k_tax]}
    assert bp.link_company(comp_tax, raw_by_tax, {"CASCADE FINL": [f_trust_tax, f_no_10k_tax]}) == []


def test_annual_report_forms_ignore_amendments_and_nt(tmp_path: Path) -> None:
    sec_zip = tmp_path / "submissions.zip"
    member = {
        "cik": "55",
        "ein": "941234567",
        "sic": "6021",
        "name": "PACIFIC BANCORP",
        "addresses": {"business": {"stateOrCountry": "CA"}},
        "formerNames": [],
        "filings": {
            "recent": {
                "form": [
                    "10-K",
                    "10-K/A",
                    "10-K405",
                    "10-K405/A",
                    "10-KSB",
                    "10-KSB/A",
                    "10-KT",
                    "NT 10-K",
                    "NT 10-K/A",
                    "10-Q",
                    "8-K",
                ],
                "filingDate": [
                    "2023-02-28",
                    "2023-05-01",
                    "2001-03-15",
                    "2001-06-10",
                    "1999-03-30",
                    "1999-07-01",
                    "2010-02-15",
                    "2024-03-01",
                    "2024-03-05",
                    "2023-08-05",
                    "2023-09-01",
                ],
            },
            "files": [{"name": "CIK0000000055-submissions-001.json"}],
        },
    }
    older_page = {
        "form": ["10-K", "10-K/A", "NT 10-K"],
        "filingDate": ["1996-03-20", "1996-04-20", "1997-03-31"],
    }
    only_amendments = {
        "cik": "56",
        "ein": "947654321",
        "sic": "6021",
        "name": "AMENDMENT ONLY CORP",
        "addresses": {"business": {"stateOrCountry": "CA"}},
        "formerNames": [],
        "filings": {
            "recent": {
                "form": ["10-K/A", "NT 10-K", "10-Q"],
                "filingDate": ["2022-04-01", "2022-03-15", "2022-08-01"],
            },
            "files": [],
        },
    }
    sec_zip.write_bytes(
        _zip_bytes(
            {
                "CIK0000000055.json": json.dumps(member),
                "CIK0000000055-submissions-001.json": json.dumps(older_page),
                "CIK0000000056.json": json.dumps(only_amendments),
            }
        )
    )

    filers = bp.load_wanted_filers(
        sec_zip,
        frozenset({"941234567", "947654321"}),
        frozenset(),
        workers=2,
    )
    by_cik = {f.cik: f for f in filers}
    assert by_cik["0000000055"].reports == (
        "1996-03-20",
        "1999-03-30",
        "2001-03-15",
        "2010-02-15",
        "2023-02-28",
    )
    assert by_cik["0000000056"].reports == ()
    by_tax, _ = bp.index_filers(filers)
    assert "947654321" not in by_tax


def test_window_edges_to_the_day() -> None:
    # 2022-01-01 - 365 days = 2021-01-01; 2022-01-01 + 548 days = 2023-07-03.
    filer = _filer(cik="0000000100", name="SOLAR BANCORP", reports=("2022-01-01",))
    win_start, win_end = bp.window(filer)
    assert (win_start, win_end) == (date(2021, 1, 1), date(2023, 7, 3))

    links = {"10": [bp.Link(filer=filer, evidence="name")]}

    # Wide-open bank is clipped exactly to [2021-01-01, 2023-07-03].
    wide = {"10": _company(rssd="10", name="SOLAR BANCORP", opened=date(2015, 1, 1), ended=date(2030, 1, 1))}
    spans = bp.bank_spans("1", "10", wide, {}, links)
    assert len(spans) == 1
    assert (spans[0].valid_from, spans[0].valid_to) == (date(2021, 1, 1), date(2023, 7, 3))

    # Bank closing one day before window starts -> no span; closing on first day -> 1-day span.
    before = {"10": _company(rssd="10", name="SOLAR BANCORP", opened=date(2015, 1, 1), ended=date(2020, 12, 31))}
    assert bp.bank_spans("1", "10", before, {}, links) == []

    on_first = {"10": _company(rssd="10", name="SOLAR BANCORP", opened=date(2015, 1, 1), ended=date(2021, 1, 1))}
    first_spans = bp.bank_spans("1", "10", on_first, {}, links)
    assert [(s.valid_from, s.valid_to) for s in first_spans] == [(date(2021, 1, 1), date(2021, 1, 1))]

    # Bank opening on last day -> 1-day span; opening one day after window ends -> no span.
    on_last = {"10": _company(rssd="10", name="SOLAR BANCORP", opened=date(2023, 7, 3), ended=date(2030, 1, 1))}
    last_spans = bp.bank_spans("1", "10", on_last, {}, links)
    assert [(s.valid_from, s.valid_to) for s in last_spans] == [(date(2023, 7, 3), date(2023, 7, 3))]

    after = {"10": _company(rssd="10", name="SOLAR BANCORP", opened=date(2023, 7, 4), ended=date(2030, 1, 1))}
    assert bp.bank_spans("1", "10", after, {}, links) == []


def test_change_of_owner_gives_two_spans_without_overlap() -> None:
    bank = _company(rssd="1", name="METRO BANK", opened=date(2010, 1, 1), ended=date(2024, 12, 31))
    owner_a = _company(rssd="2", name="ALPHA BANCORP")
    owner_b = _company(rssd="3", name="BETA BANCORP")
    filer_a = _filer(cik="0000000201", name="ALPHA BANCORP", reports=("2010-03-01", "2024-03-01"))
    filer_b = _filer(cik="0000000202", name="BETA BANCORP", reports=("2010-03-01", "2024-03-01"))

    companies = {"1": bank, "2": owner_a, "3": owner_b}
    rels = {
        "1": [
            bp.Relation(parent="2", child="1", start=date(2010, 1, 1), end=date(2017, 6, 30), equity=100.0),
            bp.Relation(parent="3", child="1", start=date(2017, 7, 1), end=date(2024, 12, 31), equity=100.0),
        ]
    }
    links = {
        "2": [bp.Link(filer=filer_a, evidence="tax number and name")],
        "3": [bp.Link(filer=filer_b, evidence="tax number and name")],
    }

    spans = bp.bank_spans("900", "1", companies, rels, links)
    assert [(s.company_rssd, s.cik, s.valid_from, s.valid_to) for s in spans] == [
        ("2", "0000000201", date(2010, 1, 1), date(2017, 6, 30)),
        ("3", "0000000202", date(2017, 7, 1), date(2024, 12, 31)),
    ]


def test_grandparent_link_and_nearest_wins_over_top() -> None:
    bank = _company(rssd="10", name="VALLEY BANK", opened=date(2015, 1, 1), ended=date(2023, 12, 31))
    mid = _company(rssd="20", name="MID TIER HLDG")
    top = _company(rssd="30", name="TOP TIER BANCORP")

    filer_mid = _filer(cik="0000000301", name="MID TIER HLDG", reports=("2016-01-01", "2018-01-01"))
    filer_top = _filer(cik="0000000302", name="TOP TIER BANCORP", reports=("2015-03-01", "2023-03-01"))

    companies = {"10": bank, "20": mid, "30": top}
    rels = {
        "10": [bp.Relation(parent="20", child="10", start=date(2015, 1, 1), end=date(9999, 12, 31), equity=100.0)],
        "20": [bp.Relation(parent="30", child="20", start=date(2015, 1, 1), end=date(9999, 12, 31), equity=100.0)],
    }

    # Only grandparent linked -> levels_up == 2.
    gp_only = bp.bank_spans(
        "42",
        "10",
        companies,
        rels,
        {"30": [bp.Link(filer=filer_top, evidence="name")]},
    )
    assert [(s.company_rssd, s.levels_up, s.cik, s.valid_from, s.valid_to) for s in gp_only] == [
        ("30", 2, "0000000302", date(2015, 1, 1), date(2023, 12, 31))
    ]

    # Both mid (active 2015-01-01..2019-07-03) and top (entire period) linked:
    # nearest (levels_up=1) wins while mid's filer reports, then falls through to grandparent (levels_up=2).
    mid_start, mid_end = bp.window(filer_mid)
    assert (mid_start, mid_end) == (date(2015, 1, 1), date(2019, 7, 3))
    both = bp.bank_spans(
        "42",
        "10",
        companies,
        rels,
        {
            "20": [bp.Link(filer=filer_mid, evidence="name")],
            "30": [bp.Link(filer=filer_top, evidence="name")],
        },
    )
    assert [(s.company_rssd, s.levels_up, s.cik, s.valid_from, s.valid_to) for s in both] == [
        ("20", 1, "0000000301", date(2015, 1, 1), date(2019, 7, 3)),
        ("30", 2, "0000000302", date(2019, 7, 4), date(2023, 12, 31)),
    ]


def test_same_level_and_same_company_tie_breakers() -> None:
    bank = _company(rssd="1", name="HARBOR BANK", opened=date(2021, 1, 1), ended=date(2021, 12, 31))
    # Same level: RSSD "20" vs RSSD "100" with equal equity -> numeric 20 < 100 wins; higher equity wins first.
    p_small_rssd = _company(rssd="20", name="TWENTY BANCORP")
    p_large_rssd = _company(rssd="100", name="HUNDRED BANCORP")
    f20 = _filer(cik="0000000420", name="TWENTY BANCORP", reports=("2021-03-01",))
    f100 = _filer(cik="0000000499", name="HUNDRED BANCORP", reports=("2021-03-01",))

    companies = {"1": bank, "20": p_small_rssd, "100": p_large_rssd}
    links = {
        "20": [bp.Link(filer=f20, evidence="name")],
        "100": [bp.Link(filer=f100, evidence="name")],
    }

    equal_eq_rels = {
        "1": [
            bp.Relation(parent="100", child="1", start=date(2020, 1, 1), end=date(2022, 12, 31), equity=50.0),
            bp.Relation(parent="20", child="1", start=date(2020, 1, 1), end=date(2022, 12, 31), equity=50.0),
        ]
    }
    spans_eq = bp.bank_spans("7", "1", companies, equal_eq_rels, links)
    assert [s.company_rssd for s in spans_eq] == ["20"]

    higher_eq_rels = {
        "1": [
            bp.Relation(parent="100", child="1", start=date(2020, 1, 1), end=date(2022, 12, 31), equity=80.0),
            bp.Relation(parent="20", child="1", start=date(2020, 1, 1), end=date(2022, 12, 31), equity=50.0),
        ]
    }
    spans_hi = bp.bank_spans("7", "1", companies, higher_eq_rels, links)
    assert [s.company_rssd for s in spans_hi] == ["100"]

    # Same company, several filers valid: equal cleaned names > tax evidence > more reports > smaller CIK.
    f_shared_word_tax = _filer(
        cik="0000000001",
        name="HARBOR HOLDINGS",
        reports=("2020-03-01", "2021-03-01", "2022-03-01"),
    )
    f_equal_name_only = _filer(cik="0000000050", name="HARBOR BANK", reports=("2021-03-01",))
    f_tax_and_name_short = _filer(cik="0000000040", name="HARBOR BANK", reports=("2021-03-01",))
    f_tax_and_name_long_hi_cik = _filer(
        cik="0000000030",
        name="HARBOR BANK",
        reports=("2020-03-01", "2021-03-01"),
    )
    f_tax_and_name_long_lo_cik = _filer(
        cik="0000000009",
        name="HARBOR BANK",
        reports=("2020-03-01", "2021-03-01"),
    )

    # 1) Equal cleaned name ("name") beats shared-word-only tax ("tax number") even with fewer reports.
    s1 = bp.bank_spans(
        "7",
        "1",
        {"1": bank},
        {},
        {
            "1": [
                bp.Link(f_shared_word_tax, "tax number"),
                bp.Link(f_equal_name_only, "name"),
            ]
        },
    )
    assert [s.cik for s in s1] == ["0000000050"]

    # 2) Tax + equal name beats name-only; longer report series beats shorter; smaller numeric CIK breaks tie.
    s2 = bp.bank_spans(
        "7",
        "1",
        {"1": bank},
        {},
        {
            "1": [
                bp.Link(f_equal_name_only, "name"),
                bp.Link(f_tax_and_name_short, "tax number and name"),
                bp.Link(f_tax_and_name_long_hi_cik, "tax number and name"),
                bp.Link(f_tax_and_name_long_lo_cik, "tax number and name"),
            ]
        },
    )
    assert [s.cik for s in s2] == ["0000000009"]


def test_cycle_terminates_and_unlinked_bank_gives_no_span() -> None:
    a = _company(rssd="1", name="BANK ONE", opened=date(2020, 1, 1), ended=date(2023, 12, 31))
    b = _company(rssd="2", name="HOLDING TWO")
    c = _company(rssd="3", name="HOLDING THREE")
    companies = {"1": a, "2": b, "3": c}
    cyclic_rels = {
        "1": [
            bp.Relation(parent="1", child="1", start=date(2020, 1, 1), end=date(9999, 12, 31), equity=100.0),
            bp.Relation(parent="2", child="1", start=date(2020, 1, 1), end=date(9999, 12, 31), equity=100.0),
        ],
        "2": [bp.Relation(parent="3", child="2", start=date(2020, 1, 1), end=date(9999, 12, 31), equity=100.0)],
        "3": [bp.Relation(parent="1", child="3", start=date(2020, 1, 1), end=date(9999, 12, 31), equity=100.0)],
    }

    # Cycle with a link at node 3 finishes without looping.
    f3 = _filer(cik="0000000503", name="HOLDING THREE", reports=("2021-01-01", "2023-01-01"))
    spans = bp.bank_spans("11", "1", companies, cyclic_rels, {"3": [bp.Link(f3, "name")]})
    assert [(s.company_rssd, s.levels_up, s.valid_from, s.valid_to) for s in spans] == [
        ("3", 2, date(2020, 1, 2), date(2023, 12, 31))
    ]

    # Cycle with a non-matching out-of-window link also terminates cleanly with [].
    f_old = _filer(cik="0000000504", name="HOLDING THREE", reports=("1998-03-01",))
    assert bp.bank_spans("11", "1", companies, cyclic_rels, {"3": [bp.Link(f_old, "name")]}) == []

    # Standalone bank with no owner and no filer gives [].
    assert bp.bank_spans("12", "1", {"1": a}, {}, {}) == []


def test_merge_equal_neighbours_but_preserve_gaps() -> None:
    bank = _company(rssd="1", name="SUMMIT BANK", opened=date(2018, 1, 1), ended=date(2024, 12, 31))
    parent = _company(rssd="2", name="SUMMIT BANCORP")
    unlinked_other = _company(rssd="3", name="SIDE INVESTORS LLC")
    filer = _filer(cik="0000000600", name="SUMMIT BANCORP", reports=("2018-03-01", "2024-03-01"))

    companies = {"1": bank, "2": parent, "3": unlinked_other}
    # Side relationship starts and ends mid-period, creating extra change points while parent stays the winner.
    rels = {
        "1": [
            bp.Relation(parent="2", child="1", start=date(2018, 1, 1), end=date(2024, 12, 31), equity=100.0),
            bp.Relation(parent="3", child="1", start=date(2020, 5, 10), end=date(2021, 9, 15), equity=10.0),
        ]
    }
    links = {"2": [bp.Link(filer=filer, evidence="tax number and name")]}
    merged = bp.bank_spans("50", "1", companies, rels, links)
    assert len(merged) == 1
    assert (merged[0].valid_from, merged[0].valid_to) == (date(2018, 1, 1), date(2024, 12, 31))

    # Non-neighbouring intervals separated by an unlinked gap must NOT be merged.
    gap_rels = {
        "1": [
            bp.Relation(parent="2", child="1", start=date(2018, 1, 1), end=date(2019, 12, 31), equity=100.0),
            bp.Relation(parent="2", child="1", start=date(2021, 1, 1), end=date(2024, 12, 31), equity=100.0),
        ]
    }
    gapped = bp.bank_spans("50", "1", companies, gap_rels, links)
    assert [(s.valid_from, s.valid_to) for s in gapped] == [
        (date(2018, 1, 1), date(2019, 12, 31)),
        (date(2021, 1, 1), date(2024, 12, 31)),
    ]


def test_missing_nic_file_raises_source_error_with_download_url(tmp_path: Path) -> None:
    nic_dir = tmp_path / "nic"
    nic_dir.mkdir()
    (nic_dir / bp.NIC_ACTIVE_ZIP).write_bytes(_zip_bytes({"active.xml": "<ROOT/>"}))
    (nic_dir / bp.NIC_CLOSED_ZIP).write_bytes(_zip_bytes({"closed.xml": "<ROOT/>"}))
    # XML_RELATIONSHIPS.zip intentionally missing.

    with pytest.raises(SourceError) as exc_info:
        bp.main(
            [
                "--nic-dir",
                str(nic_dir),
                "--institutions",
                str(tmp_path / "inst.csv"),
                "--out",
                str(tmp_path / "out.csv"),
            ]
        )
    msg = str(exc_info.value)
    assert "XML_RELATIONSHIPS.zip" in msg
    assert "https://www.ffiec.gov/npw/FinancialReport/DataDownload" in msg


def test_corrupt_sec_header_raises_source_error(tmp_path: Path) -> None:
    sec_zip = tmp_path / "bad_submissions.zip"
    sec_zip.write_bytes(
        _zip_bytes(
            {
                "CIK0000000001.json": '{"cik": "1", "name": BROKEN_JSON, "filings": {"recent": {}}}',
            }
        )
    )
    with pytest.raises(SourceError, match="CIK0000000001.json"):
        bp.load_wanted_filers(sec_zip, frozenset(), frozenset(), workers=1)


def test_main_end_to_end_on_tiny_zips_and_no_tax_numbers_leaked(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    secret_tax_1 = "943334444"
    secret_tax_2 = "528887777"

    nic_dir = tmp_path / "nic"
    nic_dir.mkdir()

    active_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<ATTRIBUTES_DATA xmlns="https://www.ffiec.gov/nic">
  <ATTRIBUTES id_rssd="1001" dt_start="20000101" dt_end="99991231">
    <nm_lgl>GLACIER COMMUNITY BANK</nm_lgl>
    <state_abbr_nm>MT</state_abbr_nm>
    <ID_TAX>0</ID_TAX>
    <dt_open>20050101</dt_open>
    <dt_exist_term>99991231</dt_exist_term>
  </ATTRIBUTES>
  <ATTRIBUTES id_rssd="2001" dt_start="20000101" dt_end="99991231">
    <nm_lgl>GLACIER BANCORP, INC.</nm_lgl>
    <state_abbr_nm>MT</state_abbr_nm>
    <ID_TAX>{secret_tax_1}</ID_TAX>
    <dt_open>0</dt_open>
    <dt_exist_term>99991231</dt_exist_term>
  </ATTRIBUTES>
  <ATTRIBUTES id_rssd="1002" dt_start="20000101" dt_end="99991231">
    <nm_lgl>LONE PINE STATE BANK</nm_lgl>
    <state_abbr_nm>TX</state_abbr_nm>
    <ID_TAX>000000000</ID_TAX>
    <dt_open>20100101</dt_open>
    <dt_exist_term>99991231</dt_exist_term>
  </ATTRIBUTES>
</ATTRIBUTES_DATA>
"""

    closed_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<ATTRIBUTES_DATA xmlns="https://www.ffiec.gov/nic">
  <ATTRIBUTES id_rssd="1003" dt_start="19950101" dt_end="99991231">
    <nm_lgl>COASTAL THRIFT BANK</nm_lgl>
    <state_abbr_nm>WA</state_abbr_nm>
    <ID_TAX>0</ID_TAX>
    <dt_open>19950101</dt_open>
    <dt_exist_term>20080925</dt_exist_term>
  </ATTRIBUTES>
  <ATTRIBUTES id_rssd="2003" dt_start="19950101" dt_end="99991231">
    <nm_lgl>COASTAL MUTUAL INC.</nm_lgl>
    <state_abbr_nm>WA</state_abbr_nm>
    <ID_TAX></ID_TAX>
    <dt_open>19940101</dt_open>
    <dt_exist_term>20080926</dt_exist_term>
  </ATTRIBUTES>
  <ATTRIBUTES id_rssd="1004" dt_start="20100101" dt_end="99991231">
    <nm_lgl>OAKRIDGE NATIONAL BANK</nm_lgl>
    <state_abbr_nm>MD</state_abbr_nm>
    <ID_TAX>{secret_tax_2}</ID_TAX>
    <dt_open>20120601</dt_open>
    <dt_exist_term>20201231</dt_exist_term>
  </ATTRIBUTES>
</ATTRIBUTES_DATA>
"""

    relationships_xml = """<?xml version="1.0" encoding="UTF-8"?>
<RELATIONSHIPS_DATA xmlns="https://www.ffiec.gov/nic">
  <RELATIONSHIPS id_rssd_parent="2001" id_rssd_offspring="1001" dt_start="20050101" reln_lvl="1">
    <dt_end>99991231</dt_end>
    <ctrl_ind>1</ctrl_ind>
    <pct_equity>100.00</pct_equity>
  </RELATIONSHIPS>
  <RELATIONSHIPS id_rssd_parent="2003" id_rssd_offspring="1003" dt_start="19950101" reln_lvl="1">
    <dt_end>99991231</dt_end>
    <ctrl_ind>1</ctrl_ind>
    <pct_equity>100</pct_equity>
  </RELATIONSHIPS>
  <RELATIONSHIPS id_rssd_parent="2001" id_rssd_offspring="1002" dt_start="20100101" reln_lvl="2">
    <dt_end>99991231</dt_end>
    <ctrl_ind>1</ctrl_ind>
    <pct_equity>100</pct_equity>
  </RELATIONSHIPS>
  <RELATIONSHIPS id_rssd_parent="2001" id_rssd_offspring="1002" dt_start="20100101" reln_lvl="1">
    <dt_end>99991231</dt_end>
    <ctrl_ind>0</ctrl_ind>
    <pct_equity>15</pct_equity>
  </RELATIONSHIPS>
</RELATIONSHIPS_DATA>
"""

    (nic_dir / bp.NIC_ACTIVE_ZIP).write_bytes(_zip_bytes({"XML_ATTRIBUTES_ACTIVE.XML": active_xml}))
    (nic_dir / bp.NIC_CLOSED_ZIP).write_bytes(_zip_bytes({"XML_ATTRIBUTES_CLOSED.XML": closed_xml}))
    (nic_dir / bp.NIC_RELATIONSHIPS_ZIP).write_bytes(
        _zip_bytes({"XML_RELATIONSHIPS.XML": relationships_xml})
    )

    # Certs intentionally unsorted and variable-width ("100", "9", "55", "77") to verify numeric cert sort.
    inst_csv = tmp_path / "institutions.csv"
    inst_csv.write_text(
        "cert,fed_rssd,name\n"
        "100,1001,Glacier Community Bank\n"
        "77,1002,Lone Pine State Bank\n"
        "9,1003,Coastal Thrift Bank\n"
        "55,1004,Oakridge National Bank\n",
        encoding="utf-8",
    )

    # Include a >25 KB header before "filings" to exercise multi-chunk header scanning.
    long_former = [{"name": f"HISTORICAL SHELL {i} INC"} for i in range(700)]
    sec_zip = tmp_path / "submissions.zip"
    sec_zip.write_bytes(
        _zip_bytes(
            {
                # Matches 2001 by tax + equal cleaned name ("tax number and name").
                "CIK0000900001.json": json.dumps(
                    {
                        "cik": "900001",
                        "ein": f"{secret_tax_1[:2]}-{secret_tax_1[2:]}",
                        "sic": "6022",
                        "name": "GLACIER BANCORP INC \\DE\\",
                        "addresses": {"business": {"stateOrCountry": "MT"}},
                        "formerNames": long_former,
                        "filings": {
                            "recent": {
                                "form": ["10-K", "10-K/A"],
                                "filingDate": ["2024-02-25", "2024-04-01"],
                            },
                            "files": [{"name": "CIK0000900001-submissions-001.json"}],
                        },
                    }
                ),
                "CIK0000900001-submissions-001.json": json.dumps(
                    {
                        "form": ["10-K"],
                        "filingDate": ["2004-03-01"],
                    }
                ),
                # Matches 2003 by former name + WA state ("name"); present sec_name is LATER MERGER SUB LLC.
                "CIK0000900003.json": json.dumps(
                    {
                        "cik": "900003",
                        "ein": "",
                        "sic": "6035",
                        "name": "LATER MERGER SUB LLC",
                        "addresses": {"mailing": {"stateOrCountry": "WA"}},
                        "formerNames": [{"name": "COASTAL MUTUAL INCORPORATED"}],
                        "filings": {
                            "recent": {
                                "form": ["10-K", "10-K"],
                                "filingDate": ["1996-01-01", "2008-03-01"],
                            },
                            "files": [],
                        },
                    }
                ),
                # Same former name + WA state, but SIC 6189 securitisation trust -> must be ignored.
                "CIK0000900099.json": json.dumps(
                    {
                        "cik": "900099",
                        "ein": "",
                        "sic": "6189",
                        "name": "COASTAL MUTUAL TRUST 2006-1",
                        "addresses": {"business": {"stateOrCountry": "WA"}},
                        "formerNames": [{"name": "COASTAL MUTUAL INC"}],
                        "filings": {
                            "recent": {
                                "form": ["10-K"],
                                "filingDate": ["2007-03-15"],
                            },
                            "files": [],
                        },
                    }
                ),
                # Matches 1004 directly at level 0 by tax + shared word OAKRIDGE ("tax number").
                "CIK0000900004.json": json.dumps(
                    {
                        "cik": "900004",
                        "ein": secret_tax_2,
                        "sic": "6021",
                        "name": "OAKRIDGE HOLDINGS CORP",
                        "addresses": {"business": {"stateOrCountry": "MD"}},
                        "formerNames": [],
                        "filings": {
                            "recent": {
                                "form": ["10-K", "10-K"],
                                "filingDate": ["2013-01-01", "2020-03-01"],
                            },
                            "files": [],
                        },
                    }
                ),
                # Unrelated filer -> skipped during header scan.
                "CIK0000999999.json": json.dumps(
                    {
                        "cik": "999999",
                        "ein": "112223333",
                        "sic": "3571",
                        "name": "UNRELATED WIDGETS CORP",
                        "addresses": {"business": {"stateOrCountry": "NY"}},
                        "formerNames": [],
                        "filings": {"recent": {"form": ["10-K"], "filingDate": ["2022-02-01"]}},
                    }
                ),
            }
        )
    )

    out_csv = tmp_path / "seeds" / "bank_sec_parents.csv"
    rc = bp.main(
        [
            "--nic-dir",
            str(nic_dir),
            "--institutions",
            str(inst_csv),
            "--sec-zip",
            str(sec_zip),
            "--out",
            str(out_csv),
        ]
    )
    assert rc == 0

    raw_bytes = out_csv.read_bytes()
    assert b"\r\n" not in raw_bytes
    csv_text = raw_bytes.decode("utf-8")

    with out_csv.open("r", encoding="utf-8", newline="") as fp:
        rows = list(csv.DictReader(fp))
        assert tuple(rows[0].keys()) == bp.SPAN_COLUMNS

    # Certs sorted numerically: 9, 55, 100 (cert 77 has only reln_lvl=2 / ctrl_ind=0 -> unlinked).
    assert [r["cert"] for r in rows] == ["9", "55", "100"]

    by_cert = {r["cert"]: r for r in rows}
    assert by_cert["9"] == {
        "cert": "9",
        "company_rssd": "2003",
        "company_name": "COASTAL MUTUAL INC.",
        "levels_up": "1",
        "cik": "0000900003",
        "sec_name": "LATER MERGER SUB LLC",
        "evidence": "name",
        "valid_from": "1995-01-01",
        "valid_to": "2008-09-25",
    }
    assert by_cert["55"] == {
        "cert": "55",
        "company_rssd": "1004",
        "company_name": "OAKRIDGE NATIONAL BANK",
        "levels_up": "0",
        "cik": "0000900004",
        "sec_name": "OAKRIDGE HOLDINGS CORP",
        "evidence": "tax number",
        "valid_from": "2012-06-01",
        "valid_to": "2020-12-31",
    }
    assert by_cert["100"] == {
        "cert": "100",
        "company_rssd": "2001",
        "company_name": "GLACIER BANCORP, INC.",
        "levels_up": "1",
        "cik": "0000900001",
        "sec_name": "GLACIER BANCORP INC \\DE\\",
        "evidence": "tax number and name",
        "valid_from": "2005-01-01",
        "valid_to": "2025-08-26",
    }

    # Verify tax numbers never appear in CSV or stdout/stderr, and stdout prints counts only (no names).
    captured = capsys.readouterr()
    for secret in (secret_tax_1, f"{secret_tax_1[:2]}-{secret_tax_1[2:]}", secret_tax_2):
        assert secret not in csv_text
        assert secret not in captured.out
        assert secret not in captured.err

    for forbidden_name in (
        "GLACIER",
        "COASTAL",
        "OAKRIDGE",
        "LONE PINE",
        "LATER MERGER",
    ):
        assert forbidden_name not in captured.out
        assert forbidden_name not in captured.err

    assert "spans: 3" in captured.out
    assert "certs: 3" in captured.out
    assert "filers: 3" in captured.out
    assert "tax number and name: 1" in captured.out
    assert "tax number: 1" in captured.out
    assert "name: 1" in captured.out


def test_link_company_other_state_rules() -> None:
    wamu = _company(name="WASHINGTON MUTUAL, INC.", state="WA", tax_no="")
    f_tx = _filer(
        cik="0000093313",
        name="WMIH CORP",
        names=("WMIH CORP", "WASHINGTON MUTUAL INC"),
        states=("TX",),
    )

    # Accepted: 0 same-state filers, distinctive word ("WASHINGTON"), 1 eligible filer nationwide.
    by_tax, by_name = bp.index_filers([f_tx])
    assert bp.link_company(wamu, by_tax, by_name) == [
        bp.Link(filer=f_tx, evidence="name, other state")
    ]

    # Refused when a same-state filer exists (1 same-state -> "name" wins; 2 same-state -> []).
    f_wa_1 = _filer(cik="0000093314", name="WASHINGTON MUTUAL INC", states=("WA",))
    f_wa_2 = _filer(cik="0000093315", name="WASHINGTON MUTUAL INCORPORATED", states=("WA",))
    by_tax, by_name = bp.index_filers([f_tx, f_wa_1])
    assert bp.link_company(wamu, by_tax, by_name) == [bp.Link(filer=f_wa_1, evidence="name")]
    by_tax, by_name = bp.index_filers([f_tx, f_wa_1, f_wa_2])
    assert bp.link_company(wamu, by_tax, by_name) == []

    # Refused when two filers in the country have the name (even if neither is in WA).
    f_or = _filer(cik="0000093316", name="WASHINGTON MUTUAL INC", states=("OR",))
    by_tax, by_name = bp.index_filers([f_tx, f_or])
    assert bp.link_company(wamu, by_tax, by_name) == []

    # Refused when cleaned name contains only common words or <3-char words.
    common_comp = _company(name="FIRST NATIONAL BANCORP, INC.", state="WA", tax_no="")
    f_common_or = _filer(cik="0000093317", name="FIRST NATIONAL BANCORP", states=("OR",))
    by_tax, by_name = bp.index_filers([f_common_or])
    assert bp.link_company(common_comp, by_tax, by_name) == []

    short_comp = _company(name="U.S. BANCORP", state="MN", tax_no="")
    f_short_de = _filer(cik="0000093318", name="US BANCORP \\DE\\", states=("DE",))
    by_tax, by_name = bp.index_filers([f_short_de])
    assert bp.link_company(short_comp, by_tax, by_name) == []

    # Refused when the company has no state.
    stateless = _company(name="WASHINGTON MUTUAL, INC.", state="  ", tax_no="")
    by_tax, by_name = bp.index_filers([f_tx])
    assert bp.link_company(stateless, by_tax, by_name) == []

    # Not overwritten when already found by tax number.
    wamu_tax = _company(name="WASHINGTON MUTUAL, INC.", state="WA", tax_no="911653725")
    f_tx_tax = _filer(
        cik="0000093313",
        name="WMIH CORP",
        tax_no="911653725",
        names=("WMIH CORP", "WASHINGTON MUTUAL INC"),
        states=("TX",),
    )
    by_tax, by_name = bp.index_filers([f_tx_tax])
    assert bp.link_company(wamu_tax, by_tax, by_name) == [
        bp.Link(filer=f_tx_tax, evidence="tax number and name")
    ]


def test_bank_name_filer_and_index_by_words() -> None:
    bank = _company(
        rssd="500",
        name="INDYMAC BANK",
        state="CA",
        opened=date(2000, 7, 1),
        ended=date(2008, 7, 11),
    )
    f_indy = _filer(
        cik="0000912595",
        name="INDYMAC BANCORP INC",
        sic="6035",
        names=("INDYMAC BANCORP INC", "INDYMAC FINANCIAL INC"),
        states=("CA", "DE"),
        reports=("2001-03-30", "2008-02-29"),
    )

    # index_by_words adds each eligible BANK_SICS filer at most once per word set.
    by_words = bp.index_by_words([f_indy])
    assert by_words == {frozenset({"INDYMAC"}): [f_indy]}
    assert bp.bank_name_filer(bank, by_words) == f_indy

    # Former-name word-set match works and all six BANK_SICS are accepted.
    for sic in ("6021", "6022", "6029", "6035", "6036", "6712"):
        f_sic = _filer(
            cik="0000912600",
            name="LATER LIQUIDATING TRUST",
            sic=sic,
            names=("LATER LIQUIDATING TRUST", "INDYMAC BANCORP"),
            states=("CA",),
            reports=("2005-03-15",),
        )
        assert bp.bank_name_filer(bank, bp.index_by_words([f_sic])) == f_sic

    # Refused when two candidates fit.
    f_indy_2 = _filer(
        cik="0000912596",
        name="INDYMAC HOLDINGS CORP",
        sic="6712",
        states=("CA",),
        reports=("2005-03-15",),
    )
    assert bp.bank_name_filer(bank, bp.index_by_words([f_indy, f_indy_2])) is None

    # Refused when filer is in another state or bank has no state.
    f_ny = _filer(
        cik="0000912597",
        name="INDYMAC BANCORP INC",
        sic="6035",
        states=("NY",),
        reports=("2005-03-15",),
    )
    assert bp.bank_name_filer(bank, bp.index_by_words([f_ny])) is None
    stateless_bank = _company(
        rssd="500",
        name="INDYMAC BANK",
        state="",
        opened=date(2000, 7, 1),
        ended=date(2008, 7, 11),
    )
    assert bp.bank_name_filer(stateless_bank, by_words) is None

    # Refused when SIC is outside BANK_SICS (both via index_by_words and direct raw dict).
    for bad_sic in ("6189", "6199", "6798", ""):
        f_bad_sic = _filer(
            cik="0000912598",
            name="INDYMAC BANCORP INC",
            sic=bad_sic,
            states=("CA",),
            reports=("2005-03-15",),
        )
        assert bp.index_by_words([f_bad_sic]) == {}
        assert bp.bank_name_filer(bank, {frozenset({"INDYMAC"}): [f_bad_sic]}) is None

    # Refused when distinctive word sets are not equal (FIRST REPUBLIC BANK vs PREFERRED CAPITAL CORP).
    frb = _company(
        rssd="501",
        name="FIRST REPUBLIC BANK",
        state="CA",
        opened=date(1985, 7, 1),
        ended=date(2023, 5, 1),
    )
    f_pref = _filer(
        cik="0001082320",
        name="FIRST REPUBLIC PREFERRED CAPITAL CORP",
        sic="6022",
        states=("CA",),
        reports=("2022-03-01",),
    )
    assert bp.bank_name_filer(frb, bp.index_by_words([f_pref])) is None
    assert bp.bank_name_filer(frb, {frozenset({"REPUBLIC"}): [f_pref]}) is None

    pref_bank = _company(
        rssd="502",
        name="FIRST REPUBLIC PREFERRED BANK",
        state="CA",
        opened=date(1985, 7, 1),
        ended=date(2023, 5, 1),
    )
    f_rep_only = _filer(
        cik="0001082321",
        name="FIRST REPUBLIC BANCORP",
        sic="6022",
        states=("CA",),
        reports=("2022-03-01",),
    )
    assert bp.bank_name_filer(pref_bank, bp.index_by_words([f_rep_only])) is None

    common_bank = _company(rssd="503", name="FIRST NATIONAL BANK", state="CA")
    f_common = _filer(cik="0001082322", name="FIRST NATIONAL BANCORP", sic="6021", states=("CA",))
    assert bp.bank_name_filer(common_bank, {frozenset(): [f_common]}) is None

    # Refused when reporting window is outside bank.opened..bank.ended; accepted on exact 1-day touch.
    # Window of 2022-01-01 report is [2021-01-01, 2023-07-03].
    f_win = _filer(
        cik="0000912599",
        name="SOLAR BANCORP",
        sic="6022",
        states=("CA",),
        reports=("2022-01-01",),
    )
    idx_win = bp.index_by_words([f_win])
    closed_before = _company(
        name="SOLAR BANK",
        state="CA",
        opened=date(2015, 1, 1),
        ended=date(2020, 12, 31),
    )
    closed_on_start = _company(
        name="SOLAR BANK",
        state="CA",
        opened=date(2015, 1, 1),
        ended=date(2021, 1, 1),
    )
    opened_on_end = _company(
        name="SOLAR BANK",
        state="CA",
        opened=date(2023, 7, 3),
        ended=date(2030, 1, 1),
    )
    opened_after = _company(
        name="SOLAR BANK",
        state="CA",
        opened=date(2023, 7, 4),
        ended=date(2030, 1, 1),
    )
    assert bp.bank_name_filer(closed_before, idx_win) is None
    assert bp.bank_name_filer(closed_on_start, idx_win) == f_win
    assert bp.bank_name_filer(opened_on_end, idx_win) == f_win
    assert bp.bank_name_filer(opened_after, idx_win) is None


def test_bank_spans_fallback_owner_gating_edges_and_merge() -> None:
    # Window of 2022-01-01 report is [2021-01-01, 2023-07-03].
    fallback = _filer(
        cik="0000000700",
        name="LATER SHELL CORP",
        sic="6022",
        names=("LATER SHELL CORP", "SOLAR BANCORP"),
        states=("CA",),
        reports=("2022-01-01",),
    )

    # Accepted on days without an owner: company_rssd="", company_name=present name, levels_up=1,
    # evidence="bank name", and window edges clipped to the exact day.
    wide = {
        "10": _company(
            rssd="10",
            name="SOLAR BANK",
            opened=date(2015, 1, 1),
            ended=date(2030, 1, 1),
        )
    }
    assert bp.bank_spans("70", "10", wide, {}, {}, fallback=fallback) == [
        bp.Span(
            cert="70",
            company_rssd="",
            company_name="LATER SHELL CORP",
            levels_up=1,
            cik="0000000700",
            sec_name="LATER SHELL CORP",
            evidence="bank name",
            valid_from=date(2021, 1, 1),
            valid_to=date(2023, 7, 3),
        )
    ]

    before = {
        "10": _company(rssd="10", name="SOLAR BANK", opened=date(2015, 1, 1), ended=date(2020, 12, 31))
    }
    on_first = {
        "10": _company(rssd="10", name="SOLAR BANK", opened=date(2015, 1, 1), ended=date(2021, 1, 1))
    }
    on_last = {
        "10": _company(rssd="10", name="SOLAR BANK", opened=date(2023, 7, 3), ended=date(2030, 1, 1))
    }
    after = {
        "10": _company(rssd="10", name="SOLAR BANK", opened=date(2023, 7, 4), ended=date(2030, 1, 1))
    }
    assert bp.bank_spans("70", "10", before, {}, {}, fallback=fallback) == []
    assert [
        (s.valid_from, s.valid_to)
        for s in bp.bank_spans("70", "10", on_first, {}, {}, fallback=fallback)
    ] == [(date(2021, 1, 1), date(2021, 1, 1))]
    assert [
        (s.valid_from, s.valid_to)
        for s in bp.bank_spans("70", "10", on_last, {}, {}, fallback=fallback)
    ] == [(date(2023, 7, 3), date(2023, 7, 3))]
    assert bp.bank_spans("70", "10", after, {}, {}, fallback=fallback) == []

    # Not used on days with a recorded owner that has no SEC filer.
    bank = _company(rssd="10", name="SOLAR BANK", opened=date(2020, 1, 1), ended=date(2024, 12, 31))
    unlinked_owner = _company(rssd="20", name="PRIVATE HLDG LLC")
    companies = {"10": bank, "20": unlinked_owner}

    full_owner_rels = {
        "10": [
            bp.Relation(
                parent="20",
                child="10",
                start=date(2020, 1, 1),
                end=date(2024, 12, 31),
                equity=100.0,
            )
        ]
    }
    assert bp.bank_spans("70", "10", companies, full_owner_rels, {}, fallback=fallback) == []

    mid_owner_rels = {
        "10": [
            bp.Relation(
                parent="20",
                child="10",
                start=date(2022, 3, 10),
                end=date(2022, 9, 20),
                equity=100.0,
            )
        ]
    }
    mid_spans = bp.bank_spans("70", "10", companies, mid_owner_rels, {}, fallback=fallback)
    assert [(s.company_rssd, s.evidence, s.valid_from, s.valid_to) for s in mid_spans] == [
        ("", "bank name", date(2021, 1, 1), date(2022, 3, 9)),
        ("", "bank name", date(2022, 9, 21), date(2023, 7, 3)),
    ]

    # Merge condition must also compare evidence even when company_rssd, levels_up, and cik match.
    f_early = _filer(cik="0000000777", name="SOLAR BANCORP", reports=("2022-01-01",))
    f_late = _filer(cik="0000000777", name="SOLAR BANCORP", reports=("2023-01-01",))
    ev_spans = bp.bank_spans(
        "70",
        "10",
        companies,
        full_owner_rels,
        {
            "20": [
                bp.Link(filer=f_early, evidence="name"),
                bp.Link(filer=f_late, evidence="tax number and name"),
            ]
        },
    )
    assert [(s.company_rssd, s.cik, s.evidence, s.valid_from, s.valid_to) for s in ev_spans] == [
        ("20", "0000000777", "name", date(2021, 1, 1), date(2021, 12, 31)),
        ("20", "0000000777", "tax number and name", date(2022, 1, 1), date(2024, 7, 2)),
    ]


def test_version2_pipeline_and_main_evidence_counts(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    nic_dir = tmp_path / "nic"
    nic_dir.mkdir()

    active_xml = "<ATTRIBUTES_DATA xmlns='https://www.ffiec.gov/nic'/>"
    closed_xml = """<?xml version="1.0" encoding="UTF-8"?>
<ATTRIBUTES_DATA xmlns="https://www.ffiec.gov/nic">
  <ATTRIBUTES id_rssd="1010" dt_start="20000101" dt_end="99991231">
    <nm_lgl>CASCADIA SAVINGS BANK</nm_lgl>
    <state_abbr_nm>WA</state_abbr_nm>
    <ID_TAX>0</ID_TAX>
    <dt_open>20000101</dt_open>
    <dt_exist_term>20080925</dt_exist_term>
  </ATTRIBUTES>
  <ATTRIBUTES id_rssd="2010" dt_start="19990101" dt_end="99991231">
    <nm_lgl>CASCADIA MUTUAL INC.</nm_lgl>
    <state_abbr_nm>WA</state_abbr_nm>
    <ID_TAX></ID_TAX>
    <dt_open>19990101</dt_open>
    <dt_exist_term>20080926</dt_exist_term>
  </ATTRIBUTES>
  <ATTRIBUTES id_rssd="1020" dt_start="20010101" dt_end="99991231">
    <nm_lgl>PASADENA THRIFT BANK</nm_lgl>
    <state_abbr_nm>CA</state_abbr_nm>
    <ID_TAX>0</ID_TAX>
    <dt_open>20010101</dt_open>
    <dt_exist_term>20080711</dt_exist_term>
  </ATTRIBUTES>
</ATTRIBUTES_DATA>
"""
    relationships_xml = """<?xml version="1.0" encoding="UTF-8"?>
<RELATIONSHIPS_DATA xmlns="https://www.ffiec.gov/nic">
  <RELATIONSHIPS id_rssd_parent="2010" id_rssd_offspring="1010" dt_start="20000101" reln_lvl="1">
    <dt_end>99991231</dt_end>
    <ctrl_ind>1</ctrl_ind>
    <pct_equity>100</pct_equity>
  </RELATIONSHIPS>
</RELATIONSHIPS_DATA>
"""

    (nic_dir / bp.NIC_ACTIVE_ZIP).write_bytes(_zip_bytes({"XML_ATTRIBUTES_ACTIVE.XML": active_xml}))
    (nic_dir / bp.NIC_CLOSED_ZIP).write_bytes(_zip_bytes({"XML_ATTRIBUTES_CLOSED.XML": closed_xml}))
    (nic_dir / bp.NIC_RELATIONSHIPS_ZIP).write_bytes(
        _zip_bytes({"XML_RELATIONSHIPS.XML": relationships_xml})
    )

    inst_csv = tmp_path / "institutions.csv"
    inst_csv.write_text(
        "cert,fed_rssd,name\n10,1010,Cascadia Savings Bank\n20,1020,Pasadena Thrift Bank\n",
        encoding="utf-8",
    )

    sec_zip = tmp_path / "submissions.zip"
    sec_zip.write_bytes(
        _zip_bytes(
            {
                # Matches 2010 via "name, other state" (WA parent, TX present address).
                "CIK0000800010.json": json.dumps(
                    {
                        "cik": "800010",
                        "ein": "",
                        "sic": "6035",
                        "name": "TEXAS REORG CORP",
                        "addresses": {"business": {"stateOrCountry": "TX"}},
                        "formerNames": [{"name": "CASCADIA MUTUAL INC"}],
                        "filings": {
                            "recent": {
                                "form": ["10-K", "10-K"],
                                "filingDate": ["2000-03-01", "2008-03-01"],
                            },
                            "files": [],
                        },
                    }
                ),
                # Loaded only via wanted_words (cleaned name PASADENA THRIFT BANCORP != PASADENA THRIFT BANK).
                "CIK0000800020.json": json.dumps(
                    {
                        "cik": "800020",
                        "ein": "",
                        "sic": "6035",
                        "name": "PASADENA THRIFT BANCORP INC",
                        "addresses": {"business": {"stateOrCountry": "CA"}},
                        "formerNames": [],
                        "filings": {
                            "recent": {
                                "form": ["10-K", "10-K"],
                                "filingDate": ["2001-03-01", "2008-02-29"],
                            },
                            "files": [],
                        },
                    }
                ),
                # Same distinctive words and state, but SIC 6798 outside BANK_SICS -> ignored.
                "CIK0000800021.json": json.dumps(
                    {
                        "cik": "800021",
                        "ein": "",
                        "sic": "6798",
                        "name": "PASADENA THRIFT REIT INC",
                        "addresses": {"business": {"stateOrCountry": "CA"}},
                        "formerNames": [],
                        "filings": {
                            "recent": {
                                "form": ["10-K"],
                                "filingDate": ["2005-03-01"],
                            },
                            "files": [],
                        },
                    }
                ),
            }
        )
    )

    loaded = bp.load_wanted_filers(
        sec_zip,
        frozenset(),
        frozenset(),
        frozenset({frozenset({"PASADENA", "THRIFT"})}),
        workers=2,
    )
    assert [f.cik for f in loaded] == ["0000800020"]

    out_csv = tmp_path / "out.csv"
    rc = bp.main(
        [
            "--nic-dir",
            str(nic_dir),
            "--institutions",
            str(inst_csv),
            "--sec-zip",
            str(sec_zip),
            "--out",
            str(out_csv),
        ]
    )
    assert rc == 0

    with out_csv.open("r", encoding="utf-8", newline="") as fp:
        rows = list(csv.DictReader(fp))

    assert rows == [
        {
            "cert": "10",
            "company_rssd": "2010",
            "company_name": "CASCADIA MUTUAL INC.",
            "levels_up": "1",
            "cik": "0000800010",
            "sec_name": "TEXAS REORG CORP",
            "evidence": "name, other state",
            "valid_from": "2000-01-01",
            "valid_to": "2008-09-25",
        },
        {
            "cert": "20",
            "company_rssd": "",
            "company_name": "PASADENA THRIFT BANCORP INC",
            "levels_up": "1",
            "cik": "0000800020",
            "sec_name": "PASADENA THRIFT BANCORP INC",
            "evidence": "bank name",
            "valid_from": "2001-01-01",
            "valid_to": "2008-07-11",
        },
    ]

    captured = capsys.readouterr()
    assert "spans: 2, certs: 2, filers: 2" in captured.out
    assert "  tax number and name: 0" in captured.out
    assert "  tax number: 0" in captured.out
    assert "  name: 0" in captured.out
    assert "  name, other state: 1" in captured.out
    assert "  bank name: 1" in captured.out


def test_legal_forms_are_not_names():
    assert bp.names_agree("INDYMAC FEDERAL BANK, FSB", ("INDYMAC BANCORP INC",))
    assert not bp.names_agree("FIRST HOME SAVINGS BANK, FSB", ("COASTAL BANK FSB",))
