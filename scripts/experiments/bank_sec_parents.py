"""Link FDIC banks to their SEC-reporting parent companies across time using FFIEC NIC ownership data.

The links missed their marks and are not part of the pipeline: docs/experiments/2026-12-31-bank-sec-parents.md.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ledgerflow.ingest.fdic import SourceError
from ledgerflow.ingest.sec import newest_local_archive, normalize_cik, parse_member_name

NIC_DOWNLOAD_URL = "https://www.ffiec.gov/npw/FinancialReport/DataDownload"
NIC_ACTIVE_ZIP = "XML_ATTRIBUTES_ACTIVE.zip"
NIC_CLOSED_ZIP = "XML_ATTRIBUTES_CLOSED.zip"
NIC_RELATIONSHIPS_ZIP = "XML_RELATIONSHIPS.zip"
NIC_REQUIRED_ZIPS: tuple[str, ...] = (NIC_ACTIVE_ZIP, NIC_CLOSED_ZIP, NIC_RELATIONSHIPS_ZIP)

SEC_HEADER_WORKERS = 12

ANNUAL_REPORT_RE = re.compile(r"^10-K[A-Z0-9]*$")
_STATE_SUFFIX_RE = re.compile(r"[/\\][A-Z]{2,3}[/\\]?\s*$")
_NON_ALNUM_RE = re.compile(r"[^A-Z0-9]+")
_NON_DIGIT_RE = re.compile(r"\D+")

_ABBREVIATIONS: dict[str, str] = {
    "BANCORPORATION": "BANCORP",
    "BANCORPORATI": "BANCORP",
    "BANCSHARES": "BANCSHARES",
    "BANKSHARES": "BANCSHARES",
    "FINANCIAL": "FINL",
    "FINANCIA": "FINL",
    "CORPORATION": "",
    "CORP": "",
    "INCORPORATED": "",
    "INC": "",
    "COMPANY": "",
    "CO": "",
    "LTD": "",
    "LIMITED": "",
    "LLC": "",
    "THE": "",
    "AND": "",
    "OF": "",
    "NATIONAL": "NATL",
    "ASSOCIATION": "",
    "NA": "",
    "HOLDINGS": "HLDG",
    "HOLDING": "HLDG",
    "SAVINGS": "SVGS",
    "FEDERAL": "FED",
    "FIRST": "1ST",
    "GROUP": "GRP",
    "BANKING": "BKG",
}

COMMON_WORDS: frozenset[str] = frozenset(
    {
        "BANK",
        "BANC",
        "BANCORP",
        "BANCSHARES",
        "BANKERS",
        "FINL",
        "HLDG",
        "1ST",
        "NATL",
        "TRUST",
        "SVGS",
        "FED",
        "STATE",
        "COMMUNITY",
        "CITIZENS",
        "PEOPLES",
        "UNITED",
        "AMERICAN",
        "AMERICA",
        "CAPITAL",
        "COMMERCE",
        "COMMERCIAL",
        "SECURITY",
        "FARMERS",
        "MERCHANTS",
        "HOME",
        "LOAN",
        "COUNTY",
        "SERVICES",
        "GRP",
        "BKG",
        "CREDIT",
        "NEW",
        "NORTH",
        "SOUTH",
        "EAST",
        "WEST",
        "NORTHERN",
        "SOUTHERN",
        "EASTERN",
        "WESTERN",
        "VALLEY",
        "CENTRAL",
        "CITY",
        "UNION",
        "HERITAGE",
        "INTERNATIONAL",
        "MUTUAL",
        "INVESTMENT",
        "INDUSTRIES",
        "SYSTEM",
        "ENTERPRISES",
        "DELAWARE",
        "MASTER",
        "CARD",
        "FUND",
        # legal forms and their short forms say nothing about which bank it is
        "FSB",
        "SSB",
        "SLA",
        "FSLA",
        "SSLA",
        "ASSN",
        "ASSOC",
    }
)

BANK_SICS: frozenset[str] = frozenset({"6021", "6022", "6029", "6035", "6036", "6712"})

SPAN_COLUMNS: tuple[str, ...] = (
    "cert",
    "company_rssd",
    "company_name",
    "levels_up",
    "cik",
    "sec_name",
    "evidence",
    "valid_from",
    "valid_to",
)


@dataclass(frozen=True)
class Filer:
    """SEC filer metadata and sorted ISO filing dates of its annual reports."""

    cik: str
    name: str
    tax_no: str = field(repr=False)
    sic: str
    names: tuple[str, ...]
    states: frozenset[str]
    reports: tuple[str, ...]


@dataclass(frozen=True)
class Company:
    """FFIEC NIC institution or holding company."""

    rssd: str
    name: str
    state: str
    tax_no: str = field(repr=False)
    opened: date
    ended: date


@dataclass(frozen=True)
class Relation:
    """Direct controlling ownership relationship from NIC (`reln_lvl == '1'` and `ctrl_ind == '1'`)."""

    parent: str
    child: str
    start: date
    end: date
    equity: float


@dataclass(frozen=True)
class Link:
    """Static link between one NIC company and one SEC filer."""

    filer: Filer
    evidence: str


@dataclass(frozen=True)
class Span:
    """Inclusive date interval during which a bank certificate resolves to an SEC filer."""

    cert: str
    company_rssd: str
    company_name: str
    levels_up: int
    cik: str
    sec_name: str
    evidence: str
    valid_from: date
    valid_to: date


def clean_name(text: str) -> str:
    """Normalize a legal or SEC company name into comparable uppercase tokens."""
    stripped = _STATE_SUFFIX_RE.sub("", text.upper().strip())
    stripped = stripped.replace("&", " ").replace("'", "").replace(".", "")
    words = (_ABBREVIATIONS.get(word, word) for word in _NON_ALNUM_RE.sub(" ", stripped).split())
    return " ".join(word for word in words if word)


def _distinctive_words(cleaned_name: str) -> set[str]:
    return {word for word in cleaned_name.split() if len(word) >= 3 and word not in COMMON_WORDS}


def names_agree(company_name: str, filer_names: Iterable[str]) -> bool:
    """Return True if cleaned names are equal (and non-empty) or share a word outside COMMON_WORDS."""
    cleaned_company = clean_name(company_name)
    if not cleaned_company:
        return False
    company_words = _distinctive_words(cleaned_company)
    for candidate in filer_names:
        cleaned_candidate = clean_name(candidate)
        if not cleaned_candidate:
            continue
        if cleaned_candidate == cleaned_company:
            return True
        if company_words and any(word in company_words for word in cleaned_candidate.split()):
            return True
    return False


def window(filer: Filer) -> tuple[date, date]:
    """Return the inclusive `(start, end)` reporting window of a filer (first - 365d, last + 548d)."""
    if not filer.reports:
        raise ValueError("filer has no annual reports")
    first = date.fromisoformat(min(filer.reports))
    last = date.fromisoformat(max(filer.reports))
    return first - timedelta(days=365), last + timedelta(days=548)


def _clean_tax(raw: str) -> str:
    digits = _NON_DIGIT_RE.sub("", raw)
    if not digits or not digits.strip("0"):
        return ""
    return digits.zfill(9)


def _is_eligible_filer(filer: Filer) -> bool:
    return bool(filer.reports) and filer.sic.strip() != "6189"


def _all_filer_names(filer: Filer) -> tuple[str, ...]:
    if not filer.name:
        return filer.names
    if filer.name in filer.names:
        return filer.names
    return (filer.name, *filer.names)


def index_filers(
    filers: Iterable[Filer],
) -> tuple[dict[str, list[Filer]], dict[str, list[Filer]]]:
    """Build `(by_tax, by_name)` lookup dictionaries over eligible filers."""
    by_tax: dict[str, list[Filer]] = defaultdict(list)
    by_name: dict[str, list[Filer]] = defaultdict(list)
    for filer in filers:
        if not _is_eligible_filer(filer):
            continue
        tax = _clean_tax(filer.tax_no)
        if tax:
            by_tax[tax].append(filer)
        cleaned_names = {clean_name(name) for name in _all_filer_names(filer)} - {""}
        for cleaned in cleaned_names:
            by_name[cleaned].append(filer)
    return dict(by_tax), dict(by_name)


def index_by_words(filers: Iterable[Filer]) -> dict[frozenset[str], list[Filer]]:
    """Build lookup dictionary from non-empty distinctive word sets to eligible bank-SIC filers."""
    by_words: dict[frozenset[str], list[Filer]] = defaultdict(list)
    for filer in filers:
        if not _is_eligible_filer(filer) or filer.sic.strip() not in BANK_SICS:
            continue
        word_sets = {
            frozenset(words)
            for name in _all_filer_names(filer)
            if (words := _distinctive_words(clean_name(name)))
        }
        for word_set in word_sets:
            by_words[word_set].append(filer)
    return dict(by_words)


def bank_name_filer(
    bank: Company,
    filers_by_words: Mapping[frozenset[str], Sequence[Filer]],
) -> Filer | None:
    """Return the unique eligible bank-SIC filer matching `bank` by state, distinctive words, and life."""
    state = bank.state.strip().upper()
    if not state or bank.ended < bank.opened:
        return None
    bank_words = frozenset(_distinctive_words(clean_name(bank.name)))
    if not bank_words:
        return None

    fitting: list[Filer] = []
    seen: set[str] = set()
    for filer in filers_by_words.get(bank_words, ()):
        if filer.cik in seen:
            continue
        seen.add(filer.cik)
        if not _is_eligible_filer(filer) or filer.sic.strip() not in BANK_SICS:
            continue
        filer_states = {st.strip().upper() for st in filer.states if st.strip()}
        if state not in filer_states:
            continue
        filer_word_sets = {
            frozenset(words)
            for name in _all_filer_names(filer)
            if (words := _distinctive_words(clean_name(name)))
        }
        if bank_words not in filer_word_sets:
            continue
        win_start, win_end = window(filer)
        if win_end < bank.opened or win_start > bank.ended:
            continue
        fitting.append(filer)

    return fitting[0] if len(fitting) == 1 else None


def link_company(
    company: Company,
    by_tax: Mapping[str, Sequence[Filer]],
    by_name: Mapping[str, Sequence[Filer]],
) -> list[Link]:
    """Link one NIC company to SEC filers under Rules 2 and 3."""
    cleaned_company = clean_name(company.name)
    if not cleaned_company:
        return []

    found: dict[str, Link] = {}
    tax = _clean_tax(company.tax_no)
    if tax:
        tax_candidates: list[Filer] = []
        for key in dict.fromkeys((tax, company.tax_no, tax.lstrip("0"))):
            if key and key in by_tax:
                tax_candidates.extend(by_tax[key])
        seen_tax: set[str] = set()
        for filer in tax_candidates:
            if filer.cik in seen_tax:
                continue
            seen_tax.add(filer.cik)
            if not _is_eligible_filer(filer) or _clean_tax(filer.tax_no) != tax:
                continue
            filer_names = _all_filer_names(filer)
            cleaned_filer_names = {clean_name(name) for name in filer_names} - {""}
            if cleaned_company in cleaned_filer_names:
                found[filer.cik] = Link(filer=filer, evidence="tax number and name")
            elif names_agree(company.name, filer_names):
                found[filer.cik] = Link(filer=filer, evidence="tax number")

    state = company.state.strip().upper()
    if state:
        same_state: list[Filer] = []
        all_states: list[Filer] = []
        seen_name: set[str] = set()
        for filer in by_name.get(cleaned_company, ()):
            if filer.cik in seen_name:
                continue
            seen_name.add(filer.cik)
            if not _is_eligible_filer(filer):
                continue
            cleaned_filer_names = {clean_name(name) for name in _all_filer_names(filer)} - {""}
            if cleaned_company not in cleaned_filer_names:
                continue
            all_states.append(filer)
            filer_states = {st.strip().upper() for st in filer.states if st.strip()}
            if state in filer_states:
                same_state.append(filer)
        if len(same_state) == 1:
            if same_state[0].cik not in found:
                found[same_state[0].cik] = Link(filer=same_state[0], evidence="name")
        elif (
            len(same_state) == 0
            and len(all_states) == 1
            and _distinctive_words(cleaned_company)
            and all_states[0].cik not in found
        ):
            found[all_states[0].cik] = Link(filer=all_states[0], evidence="name, other state")

    return list(found.values())


def _id_sort_key(raw: str) -> tuple[int, int, str]:
    stripped = raw.strip()
    if stripped.isdigit():
        return (0, int(stripped), stripped)
    return (1, 0, stripped)


def bank_spans(
    cert: str,
    bank_rssd: str,
    companies: Mapping[str, Company],
    relations_by_child: Mapping[str, Sequence[Relation]],
    links: Mapping[str, Sequence[Link]],
    fallback: Filer | None = None,
) -> list[Span]:
    """Resolve one bank certificate to merged inclusive SEC parent spans under Rules 1, 4, and 5."""
    bank = companies.get(bank_rssd)
    if bank is None or bank.ended < bank.opened:
        return []

    lo = bank.opened.toordinal()
    hi = bank.ended.toordinal() + 1

    fb_range: tuple[int, int] | None = None
    if fallback is not None and fallback.reports:
        fb_start, fb_end = window(fallback)
        fb_ws = fb_start.toordinal()
        fb_we = fb_end.toordinal()
        if fb_we >= lo and fb_ws < hi:
            fb_range = (fb_ws, fb_we)

    reachable: set[str] = {bank_rssd}
    stack = [bank_rssd]
    while stack:
        child = stack.pop()
        for rel in relations_by_child.get(child, ()):
            if rel.end < rel.start or rel.end < bank.opened or rel.start > bank.ended:
                continue
            if rel.parent not in reachable:
                reachable.add(rel.parent)
                stack.append(rel.parent)

    if fb_range is None and not any(
        comp_rssd in companies and links.get(comp_rssd) for comp_rssd in reachable
    ):
        return []

    points: set[int] = {lo, hi}
    if fb_range is not None:
        if lo < fb_range[0] < hi:
            points.add(fb_range[0])
        if lo < fb_range[1] + 1 < hi:
            points.add(fb_range[1] + 1)

    scored_links: dict[str, list[tuple[int, int, Link]]] = {}
    for comp_rssd in reachable:
        comp = companies.get(comp_rssd)
        comp_links = links.get(comp_rssd)
        if comp is None or not comp_links:
            continue
        cleaned_comp = clean_name(comp.name)
        ranked: list[tuple[tuple[int, int, int, tuple[int, int, str]], int, int, Link]] = []
        for lnk in comp_links:
            if not lnk.filer.reports:
                continue
            win_start, win_end = window(lnk.filer)
            ws = win_start.toordinal()
            we = win_end.toordinal()
            if we < lo or ws >= hi:
                continue
            if lo < ws < hi:
                points.add(ws)
            if lo < we + 1 < hi:
                points.add(we + 1)
            filer_cleaned = {clean_name(name) for name in _all_filer_names(lnk.filer)} - {""}
            equal_name = lnk.evidence in ("tax number and name", "name", "name, other state") or (
                bool(cleaned_comp) and cleaned_comp in filer_cleaned
            )
            has_tax = lnk.evidence in ("tax number and name", "tax number")
            rank = (
                0 if equal_name else 1,
                0 if has_tax else 1,
                -len(lnk.filer.reports),
                _id_sort_key(lnk.filer.cik),
            )
            ranked.append((rank, ws, we, lnk))
        if ranked:
            ranked.sort(key=lambda item: item[0])
            scored_links[comp_rssd] = [(ws, we, lnk) for _, ws, we, lnk in ranked]

    if not scored_links and fb_range is None:
        return []

    active_rels: dict[str, list[tuple[int, int, str, float]]] = {}
    for child in reachable:
        entries: list[tuple[int, int, str, float]] = []
        for rel in relations_by_child.get(child, ()):
            if rel.end < rel.start:
                continue
            rs = rel.start.toordinal()
            re_ = rel.end.toordinal()
            if re_ < lo or rs >= hi:
                continue
            if lo < rs < hi:
                points.add(rs)
            if lo < re_ + 1 < hi:
                points.add(re_ + 1)
            entries.append((rs, re_, rel.parent, rel.equity))
        if entries:
            active_rels[child] = entries

    sorted_points = sorted(points)
    spans: list[Span] = []
    cert_str = str(cert)

    for idx in range(len(sorted_points) - 1):
        start_ord = sorted_points[idx]
        end_ord = sorted_points[idx + 1] - 1

        visited: set[str] = {bank_rssd}
        current: list[tuple[str, float]] = [(bank_rssd, 0.0)]
        levels_up = 0
        winner: tuple[str, int, Link] | None = None

        while current:
            if len(current) > 1:
                current.sort(key=lambda item: (-item[1], _id_sort_key(item[0])))
            for comp_rssd, _equity in current:
                for ws, we, lnk in scored_links.get(comp_rssd, ()):
                    if ws <= start_ord <= we:
                        winner = (comp_rssd, levels_up, lnk)
                        break
                if winner is not None:
                    break
            if winner is not None:
                break

            next_equity: dict[str, float] = {}
            for comp_rssd, _equity in current:
                for rs, re_, parent, eq in active_rels.get(comp_rssd, ()):
                    if rs <= start_ord <= re_ and parent not in visited:
                        prev_eq = next_equity.get(parent)
                        if prev_eq is None or eq > prev_eq:
                            next_equity[parent] = eq
            if not next_equity:
                break
            visited.update(next_equity)
            current = list(next_equity.items())
            levels_up += 1

        if winner is not None:
            win_rssd, win_level, win_link = winner
            span_rssd = win_rssd
            span_company_name = companies[win_rssd].name
            span_level = win_level
            span_cik = win_link.filer.cik
            span_sec_name = win_link.filer.name
            span_evidence = win_link.evidence
        elif (
            fb_range is not None
            and fallback is not None
            and fb_range[0] <= start_ord <= fb_range[1]
            and not any(rs <= start_ord <= re_ for rs, re_, _, _ in active_rels.get(bank_rssd, ()))
        ):
            span_rssd = ""
            span_company_name = fallback.name
            span_level = 1
            span_cik = fallback.cik
            span_sec_name = fallback.name
            span_evidence = "bank name"
        else:
            continue

        valid_from = date.fromordinal(start_ord)
        valid_to = date.fromordinal(end_ord)

        if (
            spans
            and spans[-1].valid_to.toordinal() + 1 == start_ord
            and spans[-1].company_rssd == span_rssd
            and spans[-1].levels_up == span_level
            and spans[-1].cik == span_cik
            and spans[-1].evidence == span_evidence
        ):
            prev = spans[-1]
            spans[-1] = Span(
                cert=prev.cert,
                company_rssd=prev.company_rssd,
                company_name=prev.company_name,
                levels_up=prev.levels_up,
                cik=prev.cik,
                sec_name=prev.sec_name,
                evidence=prev.evidence,
                valid_from=prev.valid_from,
                valid_to=valid_to,
            )
        else:
            spans.append(
                Span(
                    cert=cert_str,
                    company_rssd=span_rssd,
                    company_name=span_company_name,
                    levels_up=span_level,
                    cik=span_cik,
                    sec_name=span_sec_name,
                    evidence=span_evidence,
                    valid_from=valid_from,
                    valid_to=valid_to,
                )
            )

    return spans


def _parse_nic_date(raw: str, *, default: date) -> date:
    text = raw.strip()
    if not text or not text.strip("0"):
        return default
    if text == "99991231":
        return date(9999, 12, 31)
    try:
        if len(text) == 8 and text.isdigit():
            return date(int(text[:4]), int(text[4:6]), int(text[6:8]))
        return date.fromisoformat(text[:10])
    except ValueError as exc:
        raise SourceError(f"invalid NIC date {raw!r}") from exc


def _iter_nic_records(zip_path: Path) -> Iterable[dict[str, str]]:
    try:
        with zipfile.ZipFile(zip_path) as zf:
            xml_members = [
                info
                for info in zf.infolist()
                if not info.is_dir() and info.filename.lower().endswith(".xml")
            ]
            if not xml_members:
                raise SourceError(f"no XML member inside {zip_path}")
            for info in xml_members:
                root: ET.Element | None = None
                depth = 0
                with zf.open(info) as fp:
                    for event, elem in ET.iterparse(fp, events=("start", "end")):
                        if event == "start":
                            depth += 1
                            if root is None:
                                root = elem
                        else:
                            depth -= 1
                            if depth == 1:
                                record: dict[str, str] = {}
                                for key, val in elem.attrib.items():
                                    record[key.split("}")[-1].lower()] = val.strip()
                                for child in elem:
                                    if child.text:
                                        record[child.tag.split("}")[-1].lower()] = child.text.strip()
                                yield record
                                elem.clear()
                                if root is not None:
                                    root.clear()
    except (zipfile.BadZipFile, ET.ParseError) as exc:
        raise SourceError(f"failed to parse NIC archive {zip_path}: {exc}") from exc


def _read_attributes_zip(zip_path: Path) -> list[Company]:
    """Worker: stream one NIC attributes XML zip into Company objects."""
    companies: list[Company] = []
    for rec in _iter_nic_records(zip_path):
        rssd = rec.get("id_rssd", "")
        if not rssd:
            raise SourceError(f"missing id_rssd in {zip_path}")
        companies.append(
            Company(
                rssd=rssd,
                name=rec.get("nm_lgl", ""),
                state=rec.get("state_abbr_nm", "").upper(),
                tax_no=_clean_tax(rec.get("id_tax", "")),
                opened=_parse_nic_date(rec.get("dt_open", ""), default=date(1, 1, 1)),
                ended=_parse_nic_date(rec.get("dt_exist_term", ""), default=date(9999, 12, 31)),
            )
        )
    return companies


def _read_relationships_zip(zip_path: Path) -> list[Relation]:
    """Worker: stream NIC relationships XML zip, keeping direct control rows."""
    relations: list[Relation] = []
    for rec in _iter_nic_records(zip_path):
        if rec.get("reln_lvl") != "1" or rec.get("ctrl_ind") != "1":
            continue
        parent = rec.get("id_rssd_parent", "")
        child = rec.get("id_rssd_offspring", "")
        if not parent or not child:
            raise SourceError(f"missing parent or offspring RSSD in {zip_path}")
        raw_eq = rec.get("pct_equity", "")
        try:
            equity = float(raw_eq) if raw_eq else 0.0
        except ValueError as exc:
            raise SourceError(f"invalid pct_equity {raw_eq!r} in {zip_path}") from exc
        relations.append(
            Relation(
                parent=parent,
                child=child,
                start=_parse_nic_date(rec.get("dt_start", ""), default=date(1, 1, 1)),
                end=_parse_nic_date(rec.get("dt_end", ""), default=date(9999, 12, 31)),
                equity=equity,
            )
        )
    return relations


def check_nic_dir(nic_dir: Path) -> tuple[Path, Path, Path]:
    """Verify all three FFIEC NIC bulk zips exist in `nic_dir`."""
    paths: list[Path] = []
    for filename in NIC_REQUIRED_ZIPS:
        path = nic_dir / filename
        if not path.is_file():
            raise SourceError(
                f"missing {filename} in {nic_dir}; "
                f"it must be downloaded by hand from {NIC_DOWNLOAD_URL}"
            )
        paths.append(path)
    return paths[0], paths[1], paths[2]


def load_nic(nic_dir: Path) -> tuple[dict[str, Company], dict[str, list[Relation]]]:
    """Read active attributes, closed attributes, and relationships in three parallel processes."""
    active_path, closed_path, rels_path = check_nic_dir(nic_dir)
    with ProcessPoolExecutor(max_workers=3) as pool:
        fut_closed = pool.submit(_read_attributes_zip, closed_path)
        fut_active = pool.submit(_read_attributes_zip, active_path)
        fut_rels = pool.submit(_read_relationships_zip, rels_path)
        closed_companies = fut_closed.result()
        active_companies = fut_active.result()
        relations = fut_rels.result()

    companies: dict[str, Company] = {}
    for comp in closed_companies:
        companies[comp.rssd] = comp
    for comp in active_companies:
        companies[comp.rssd] = comp

    relations_by_child: dict[str, list[Relation]] = defaultdict(list)
    for rel in relations:
        relations_by_child[rel.child].append(rel)
    return companies, dict(relations_by_child)


def _read_sec_header(zf: zipfile.ZipFile, member_name: str) -> dict[str, Any]:
    """Read and parse only the header fields before `\"filings\"` of one SEC submissions JSON member."""
    marker = b'"filings"'
    buf = bytearray()
    search_from = 0
    try:
        with zf.open(member_name) as fp:
            while True:
                chunk = fp.read(16_384)
                if not chunk:
                    break
                buf.extend(chunk)
                while True:
                    pos = buf.find(marker, search_from)
                    if pos < 0:
                        search_from = max(0, len(buf) - len(marker))
                        break
                    if pos + len(marker) + 8 > len(buf):
                        extra = fp.read(64)
                        if extra:
                            buf.extend(extra)
                    after = bytes(buf[pos + len(marker) :]).lstrip()
                    if after.startswith(b":"):
                        prefix = bytes(buf[:pos]).rstrip()
                        if prefix.endswith(b","):
                            candidate: bytes | None = prefix[:-1] + b"}"
                        elif prefix == b"{":
                            candidate = b"{}"
                        else:
                            candidate = None
                        if candidate is not None:
                            try:
                                parsed = json.loads(candidate.decode("utf-8"))
                            except (UnicodeDecodeError, json.JSONDecodeError):
                                parsed = None
                            if isinstance(parsed, dict):
                                if prefix == b"{":
                                    buf.extend(fp.read())
                                    full = json.loads(bytes(buf).decode("utf-8"))
                                    if not isinstance(full, dict):
                                        raise SourceError(
                                            f"SEC member {member_name} is not a JSON object"
                                        )
                                    return full
                                return parsed
                    search_from = pos + len(marker)
    except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceError(f"cannot parse SEC header of {member_name}: {exc}") from exc

    try:
        parsed = json.loads(bytes(buf).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceError(f"cannot parse SEC header of {member_name}: {exc}") from exc
    if not isinstance(parsed, dict):
        raise SourceError(f"SEC member {member_name} is not a JSON object")
    return parsed


def _collect_annual_reports(
    zf: zipfile.ZipFile,
    member_name: str,
    by_basename: Mapping[str, str],
) -> tuple[str, ...]:
    """Read a full SEC submissions member and its older paging files, returning sorted 10-K dates."""
    try:
        payload = json.loads(zf.read(member_name).decode("utf-8"))
    except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SourceError(f"cannot parse SEC member {member_name}: {exc}") from exc
    if not isinstance(payload, dict):
        raise SourceError(f"SEC member {member_name} is not a JSON object")

    filings_obj = payload.get("filings")
    if filings_obj is None:
        return ()
    if not isinstance(filings_obj, dict):
        raise SourceError(f"SEC member {member_name} has invalid 'filings' field")

    blocks: list[dict[str, Any]] = []
    recent = filings_obj.get("recent")
    if isinstance(recent, dict):
        blocks.append(recent)
    for page_ref in filings_obj.get("files") or ():
        if not isinstance(page_ref, dict):
            continue
        page_name = str(page_ref.get("name") or "").strip()
        if page_name not in by_basename:
            raise SourceError(f"SEC member {member_name} names a page that is not in the archive: {page_name!r}")
        page_member = by_basename[page_name]
        try:
            page_payload = json.loads(zf.read(page_member).decode("utf-8"))
        except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise SourceError(f"cannot parse SEC paging member {page_member}: {exc}") from exc
        if not isinstance(page_payload, dict):
            raise SourceError(f"SEC paging member {page_member} is not a JSON object")
        page_block = (
            page_payload["filings"]["recent"] if "filings" in page_payload else page_payload
        )
        if isinstance(page_block, dict):
            blocks.append(page_block)

    dates: list[str] = []
    for block in blocks:
        forms = block.get("form") or []
        filing_dates = block.get("filingDate") or []
        if not isinstance(forms, list) or not isinstance(filing_dates, list):
            raise SourceError(f"SEC member {member_name} has non-list form/filingDate columns")
        try:
            pairs = zip(forms, filing_dates, strict=True)
        except ValueError as exc:
            raise SourceError(f"SEC member {member_name} has mismatched filing columns") from exc
        for form, filed in pairs:
            form_str = str(form or "").strip()
            filed_str = str(filed or "").strip()
            if filed_str and ANNUAL_REPORT_RE.match(form_str):
                try:
                    date.fromisoformat(filed_str)
                except ValueError as exc:
                    raise SourceError(
                        f"SEC member {member_name} has invalid filingDate {filed_str!r}"
                    ) from exc
                dates.append(filed_str)
    return tuple(sorted(dates))


def _scan_sec_shard(
    args: tuple[Path, int, int, frozenset[str], frozenset[str], frozenset[frozenset[str]]],
) -> list[Filer]:
    """Worker: scan headers of shard `k::n_shards`, reading full filings only for wanted filers."""
    zip_path, shard_idx, num_shards, wanted_taxes, wanted_names, wanted_words = args
    matched: list[tuple[str, str, str, str, str, tuple[str, ...], frozenset[str]]] = []

    try:
        with zipfile.ZipFile(zip_path) as zf:
            company_members: list[tuple[str, str]] = []
            by_basename: dict[str, str] = {}
            for info in zf.infolist():
                if info.is_dir():
                    continue
                basename = info.filename.rsplit("/", 1)[-1]
                by_basename[basename] = info.filename
                parsed = parse_member_name(info.filename)
                if parsed is not None:
                    company_members.append((info.filename, parsed[0]))

            for member_name, member_cik in company_members[shard_idx::num_shards]:
                header = _read_sec_header(zf, member_name)
                cik = normalize_cik(header.get("cik"), fallback=member_cik)
                present_name = str(header.get("name") or "").strip()
                tax_no = _clean_tax(str(header.get("ein") or ""))
                sic = str(header.get("sic") or "").strip()

                raw_names: list[str] = [present_name] if present_name else []
                former_list = header.get("formerNames") or []
                if not isinstance(former_list, list):
                    raise SourceError(f"SEC member {member_name} has invalid formerNames")
                for item in former_list:
                    if not isinstance(item, dict):
                        raise SourceError(f"SEC member {member_name} has invalid formerNames item")
                    former_name = str(item.get("name") or "").strip()
                    if former_name:
                        raw_names.append(former_name)
                names = tuple(dict.fromkeys(raw_names))

                tax_wanted = bool(tax_no) and tax_no in wanted_taxes
                name_wanted = any(
                    (cleaned := clean_name(candidate)) and cleaned in wanted_names
                    for candidate in names
                )
                words_wanted = (
                    bool(wanted_words)
                    and sic in BANK_SICS
                    and any(
                        (words := _distinctive_words(clean_name(candidate)))
                        and frozenset(words) in wanted_words
                        for candidate in names
                    )
                )
                if not (tax_wanted or name_wanted or words_wanted):
                    continue

                addresses = header.get("addresses") or {}
                if not isinstance(addresses, dict):
                    raise SourceError(f"SEC member {member_name} has invalid addresses")
                states_set: set[str] = set()
                for kind in ("business", "mailing"):
                    addr = addresses.get(kind)
                    if isinstance(addr, dict):
                        st = str(addr.get("stateOrCountry") or "").strip().upper()
                        if st:
                            states_set.add(st)

                matched.append(
                    (member_name, cik, present_name, tax_no, sic, names, frozenset(states_set))
                )

            filers: list[Filer] = []
            for member_name, cik, present_name, tax_no, sic, names, states in matched:
                reports = _collect_annual_reports(zf, member_name, by_basename)
                filers.append(
                    Filer(
                        cik=cik,
                        name=present_name,
                        tax_no=tax_no,
                        sic=sic,
                        names=names,
                        states=states,
                        reports=reports,
                    )
                )
            return filers
    except zipfile.BadZipFile as exc:
        raise SourceError(f"corrupt SEC submissions archive {zip_path}: {exc}") from exc


def load_wanted_filers(
    sec_zip: Path,
    wanted_taxes: frozenset[str],
    wanted_names: frozenset[str],
    wanted_words: frozenset[frozenset[str]] = frozenset(),
    *,
    workers: int = SEC_HEADER_WORKERS,
) -> list[Filer]:
    """Scan `sec_zip` across parallel worker processes and return candidate Filer records."""
    if not sec_zip.is_file():
        raise SourceError(f"missing SEC submissions archive {sec_zip}")
    try:
        with zipfile.ZipFile(sec_zip) as zf:
            company_count = sum(
                1
                for info in zf.infolist()
                if not info.is_dir() and parse_member_name(info.filename) is not None
            )
    except zipfile.BadZipFile as exc:
        raise SourceError(f"corrupt SEC submissions archive {sec_zip}: {exc}") from exc

    if company_count == 0:
        raise SourceError(f"SEC submissions archive {sec_zip} contains 0 company members")

    num_shards = max(1, min(workers, company_count))
    tasks = [
        (sec_zip, shard_idx, num_shards, wanted_taxes, wanted_names, wanted_words)
        for shard_idx in range(num_shards)
    ]
    out: list[Filer] = []
    with ProcessPoolExecutor(max_workers=num_shards) as pool:
        for batch in pool.map(_scan_sec_shard, tasks):
            out.extend(batch)
    return out


def read_institutions_csv(path: Path) -> list[tuple[str, str]]:
    """Read `(cert, fed_rssd)` pairs from an institutions CSV file."""
    if not path.is_file():
        raise SourceError(f"missing institutions CSV {path}")
    with path.open("r", encoding="utf-8-sig", newline="") as fp:
        reader = csv.DictReader(fp)
        if reader.fieldnames is None:
            raise SourceError(f"empty institutions CSV {path}")
        col_map = {col.strip().lower(): col for col in reader.fieldnames if col is not None}
        if "cert" not in col_map or "fed_rssd" not in col_map:
            raise SourceError(f"institutions CSV {path} must have cert and fed_rssd columns")
        cert_col = col_map["cert"]
        rssd_col = col_map["fed_rssd"]
        pairs: dict[str, str] = {}
        for row in reader:
            cert = (row.get(cert_col) or "").strip()
            rssd = (row.get(rssd_col) or "").strip()
            if not cert or not rssd or not rssd.strip("0"):
                continue
            try:
                int(cert)
            except ValueError as exc:
                raise SourceError(f"non-numeric cert {cert!r} in {path}") from exc
            pairs.setdefault(cert, rssd)
    return list(pairs.items())


def reachable_universe(
    bank_rssds: Iterable[str],
    companies: Mapping[str, Company],
    relations_by_child: Mapping[str, Sequence[Relation]],
) -> set[str]:
    """Collect every company RSSD reachable upwards from any bank in `bank_rssds`."""
    universe: set[str] = {rssd for rssd in bank_rssds if rssd in companies}
    stack = list(universe)
    while stack:
        child = stack.pop()
        for rel in relations_by_child.get(child, ()):
            if rel.parent not in universe:
                universe.add(rel.parent)
                stack.append(rel.parent)
    return universe


def write_spans_csv(spans: Sequence[Span], out_path: Path) -> None:
    """Write sorted spans to UTF-8 CSV with LF line endings."""
    ordered = sorted(spans, key=lambda sp: (int(sp.cert), sp.valid_from, sp.valid_to, sp.cik))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8", newline="") as fp:
        writer = csv.writer(fp, lineterminator="\n")
        writer.writerow(SPAN_COLUMNS)
        for sp in ordered:
            writer.writerow(
                (
                    sp.cert,
                    sp.company_rssd,
                    sp.company_name,
                    sp.levels_up,
                    sp.cik,
                    sp.sec_name,
                    sp.evidence,
                    sp.valid_from.isoformat(),
                    sp.valid_to.isoformat(),
                )
            )


def build_bank_parent_spans(
    *,
    nic_dir: Path,
    institutions_csv: Path,
    sec_zip: Path,
) -> list[Span]:
    """Run the full NIC + SEC + FDIC parent linkage pipeline and return sorted Span rows."""
    check_nic_dir(nic_dir)
    institutions = read_institutions_csv(institutions_csv)
    companies, relations_by_child = load_nic(nic_dir)

    universe = reachable_universe(
        (rssd for _, rssd in institutions),
        companies,
        relations_by_child,
    )
    wanted_taxes = frozenset(
        comp.tax_no
        for rssd in universe
        if (comp := companies.get(rssd)) is not None and comp.tax_no
    )
    wanted_names = frozenset(
        cleaned
        for rssd in universe
        if (comp := companies.get(rssd)) is not None and (cleaned := clean_name(comp.name))
    )
    wanted_words = frozenset(
        frozenset(words)
        for _, rssd in institutions
        if (bank := companies.get(rssd)) is not None
        and (words := _distinctive_words(clean_name(bank.name)))
    )

    filers = load_wanted_filers(sec_zip, wanted_taxes, wanted_names, wanted_words)
    by_tax, by_name = index_filers(filers)
    by_words = index_by_words(filers)

    links: dict[str, list[Link]] = {}
    for rssd in universe:
        comp = companies.get(rssd)
        if comp is None:
            continue
        comp_links = link_company(comp, by_tax, by_name)
        if comp_links:
            links[rssd] = comp_links

    all_spans: list[Span] = []
    for cert, rssd in institutions:
        bank = companies.get(rssd)
        fallback = bank_name_filer(bank, by_words) if bank is not None else None
        all_spans.extend(
            bank_spans(cert, rssd, companies, relations_by_child, links, fallback=fallback)
        )

    all_spans.sort(key=lambda sp: (int(sp.cert), sp.valid_from, sp.valid_to, sp.cik))
    return all_spans


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point for `python -m scripts.experiments.bank_sec_parents`."""
    parser = argparse.ArgumentParser(prog="python -m scripts.experiments.bank_sec_parents")
    parser.add_argument("--nic-dir", type=Path, required=True, help="directory with NIC XML zips")
    parser.add_argument("--institutions", type=Path, required=True, help="FDIC institutions CSV")
    parser.add_argument("--out", type=Path, required=True, help="output CSV path")
    parser.add_argument(
        "--sec-zip",
        type=Path,
        default=None,
        help="SEC submissions.zip (default: newest_local_archive())",
    )
    args = parser.parse_args(argv)

    check_nic_dir(args.nic_dir)
    sec_zip = args.sec_zip if args.sec_zip is not None else newest_local_archive()
    spans = build_bank_parent_spans(
        nic_dir=args.nic_dir,
        institutions_csv=args.institutions,
        sec_zip=sec_zip,
    )
    write_spans_csv(spans, args.out)

    by_evidence = Counter(sp.evidence for sp in spans)
    certs_count = len({sp.cert for sp in spans})
    filers_count = len({sp.cik for sp in spans})
    print(f"spans: {len(spans)}, certs: {certs_count}, filers: {filers_count}")
    for evidence in (
        "tax number and name",
        "tax number",
        "name",
        "name, other state",
        "bank name",
    ):
        print(f"  {evidence}: {by_evidence.get(evidence, 0)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
