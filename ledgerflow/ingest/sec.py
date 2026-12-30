"""SEC EDGAR bulk archives (`companyfacts.zip` and `submissions.zip`): download and bronze parsing."""

import json
import re
import time
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from ledgerflow.ingest import DEFAULT_SEC_LANDING_DIR, REPO_ROOT, Settings, load_settings
from ledgerflow.ingest.fdic import SourceError
from ledgerflow.ingest.http import SizeMismatchError, parse_json_lexical, stream_download

COMPANYFACTS_DATASET = "companyfacts"
SUBMISSIONS_DATASET = "submissions"
NONRELIANCE_DATASET = "nonreliance"  # read from the submissions archive, after it
ALL_DATASETS = [COMPANYFACTS_DATASET, SUBMISSIONS_DATASET, NONRELIANCE_DATASET]
ALL_BUCKETS = [f"{i:02d}" for i in range(100)]

COMPANYFACTS_URL = "https://www.sec.gov/Archives/edgar/daily-index/xbrl/companyfacts.zip"
SUBMISSIONS_URL = "https://www.sec.gov/Archives/edgar/daily-index/bulkdata/submissions.zip"
DATASET_URLS: dict[str, str] = {
    COMPANYFACTS_DATASET: COMPANYFACTS_URL,
    SUBMISSIONS_DATASET: SUBMISSIONS_URL,
}

COMPANYFACTS_TABLE = "bronze.sec_companyfacts"
SUBMISSIONS_TABLE = "bronze.sec_submissions"
NONRELIANCE_TABLE = "bronze.sec_nonreliance"

COMPANYFACTS_COLUMNS: tuple[str, ...] = (
    "cik",
    "entity_name",
    "taxonomy",
    "concept",
    "unit",
    "start",
    "end",
    "val",
    "accn",
    "fy",
    "fp",
    "form",
    "filed",
    "frame",
)
SUBMISSIONS_COLUMNS: tuple[str, ...] = (
    "cik",
    "name",
    "entity_type",
    "sic",
    "sic_description",
    "tickers",
    "exchanges",
    "fiscal_year_end",
    "state_of_incorporation",
    "category",
    "former_names",
)

NONRELIANCE_COLUMNS: tuple[str, ...] = ("cik", "accn", "form", "filed", "items")
NONRELIANCE_ITEM = "4.02"  # 8-K: previously issued financial statements should no longer be relied upon

PROGRESS_EVERY_BYTES = 100_000_000

_COMPANY_MEMBER_RE = re.compile(r"^CIK(\d{10})\.json$")
_PAGING_MEMBER_RE = re.compile(r"^CIK\d{10}-submissions-\d+\.json$")


def _lexical(value: Any) -> str | None:
    """Convert a parsed JSON scalar to its exact bronze string (or None)."""
    if value is None or isinstance(value, str):
        return value
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def sec_user_agent(
    contact_email: str | Settings | None = None, *, env_file: Path = Path(".env")
) -> str:
    """Build `LedgerFlow/0.1 <SEC_CONTACT_EMAIL>` from Settings or env/.env; raise if unset."""
    if isinstance(contact_email, Settings):
        raw = contact_email.sec_contact_email
    elif contact_email is not None:
        raw = contact_email
    else:
        raw = load_settings(env_file=env_file).sec_contact_email
    cleaned = raw.strip()
    if not cleaned or any(ch in cleaned for ch in ("\r", "\n")):
        raise SourceError(
            "SEC_CONTACT_EMAIL is not set; set it in .env or the environment "
            "(required by the SEC EDGAR fair-access policy)"
        )
    return f"LedgerFlow/0.1 {cleaned}"


def normalize_cik(raw: Any, *, fallback: str | None = None) -> str:
    """Zero-pad a numeric CIK to 10 digits (`320193` -> `'0000320193'`)."""
    text = "" if raw is None else str(raw).strip()
    if not text:
        if fallback is None:
            raise SourceError("missing SEC CIK")
        text = fallback.strip()
    if not text.isdigit() or len(text) > 10:
        raise SourceError(f"invalid SEC CIK {raw!r}")
    return text.zfill(10)


def cik_bucket(cik: str | int) -> str:
    """Return the 2-digit CIK bucket (last two digits of the 10-digit CIK)."""
    return normalize_cik(cik)[-2:]


def bucket_partition(bucket: str | int) -> str:
    code = f"{int(bucket):02d}" if isinstance(bucket, int) else bucket.strip()
    if len(code) != 2 or not code.isdigit():
        raise ValueError(f"invalid CIK bucket {bucket!r}")
    return f"cik_bucket={code}"


def is_paging_member(member_name: str) -> bool:
    """Return True for submissions paging members (`CIK##########-submissions-NNN.json`)."""
    if member_name.endswith("/"):
        return False
    basename = member_name.rsplit("/", 1)[-1]
    return bool(_PAGING_MEMBER_RE.match(basename))


def parse_member_name(member_name: str) -> tuple[str, str] | None:
    """Parse a zip member name into `(cik_10, bucket_2)`, or None for paging/non-company entries."""
    if member_name.endswith("/"):
        return None
    basename = member_name.rsplit("/", 1)[-1]
    if _PAGING_MEMBER_RE.match(basename):
        return None
    match = _COMPANY_MEMBER_RE.match(basename)
    if match is None:
        return None
    cik = match.group(1)
    return cik, cik[-2:]


def parse_buckets(spec: str) -> list[str]:
    """Parse a `--buckets` range/list such as `'00-99'` or `'00,05-07,93'` into sorted `'NN'` strings."""
    tokens = [part.strip() for part in spec.split(",") if part.strip()]
    if not tokens:
        raise ValueError("empty --buckets specification")
    selected: set[str] = set()
    for token in tokens:
        if "-" in token:
            lo_s, hi_s = token.split("-", 1)
            if not lo_s.isdigit() or not hi_s.isdigit():
                raise ValueError(f"invalid bucket range {token!r}")
            lo, hi = int(lo_s), int(hi_s)
            if not (0 <= lo <= hi <= 99):
                raise ValueError(f"bucket range {token!r} must satisfy 00 <= lo <= hi <= 99")
            for idx in range(lo, hi + 1):
                selected.add(f"{idx:02d}")
        else:
            if not token.isdigit():
                raise ValueError(f"invalid bucket {token!r}")
            idx = int(token)
            if not (0 <= idx <= 99):
                raise ValueError(f"bucket {token!r} must be between 00 and 99")
            selected.add(f"{idx:02d}")
    return sorted(selected)


def sec_source_index(dataset: str, last_modified_ymd: str, sha256_hex: str) -> str:
    return f"{dataset}:{last_modified_ymd}:{sha256_hex[:12]}"


def resolve_landing_dir(landing_dir: Path = DEFAULT_SEC_LANDING_DIR) -> Path:
    return landing_dir if landing_dir.is_absolute() else REPO_ROOT / landing_dir


def zip_dest_path(landing_dir: Path, dataset: str, last_modified_ymd: str) -> Path:
    return resolve_landing_dir(landing_dir) / dataset / last_modified_ymd / f"{dataset}.zip"


@dataclass(frozen=True)
class DownloadedArchive:
    dataset: str
    path: Path
    size_bytes: int
    wire_bytes: int
    sha256: str
    last_modified_ymd: str
    source_index: str
    skipped: bool


def download_sec_zip(
    dataset: str,
    *,
    user_agent: str,
    landing_dir: Path = DEFAULT_SEC_LANDING_DIR,
    url: str | None = None,
    opener: Callable[..., Any] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    retries: int = 5,
    timeout: float = 120.0,
    min_interval: float = 0.2,
    chunk_size: int = 1024 * 1024,
    progress_every_bytes: int = PROGRESS_EVERY_BYTES,
    quiet: bool = False,
) -> DownloadedArchive:
    """Download a bulk SEC zip to `<landing_dir>/<dataset>/<YYYYMMDD>/<dataset>.zip` (skip if present)."""
    if dataset not in DATASET_URLS and url is None:
        raise ValueError(f"unknown SEC dataset {dataset!r}")
    target_url = url or DATASET_URLS[dataset]
    t0 = time.time()

    def _progress(done: int, total: int) -> None:
        if not quiet:
            pct = (done / total * 100.0) if total else 0.0
            print(f"[{dataset} download] {done / 1e6:,.1f} / {total / 1e6:,.1f} MB ({pct:.1f}%)")

    try:
        dl = stream_download(
            target_url,
            lambda ymd: zip_dest_path(landing_dir, dataset, ymd),
            user_agent=user_agent,
            opener=opener,
            sleep=sleep,
            retries=retries,
            timeout=timeout,
            min_interval=min_interval,
            chunk_size=chunk_size,
            progress_every_bytes=progress_every_bytes,
            on_progress=_progress,
        )
    except SizeMismatchError as exc:
        raise SourceError(str(exc)) from exc

    src_idx = sec_source_index(dataset, dl.last_modified_ymd, dl.sha256)
    if not quiet:
        if dl.skipped:
            print(
                f"[{dataset} download] skipped (already on disk: {dl.size_bytes / 1e6:,.1f} MB, "
                f"{src_idx})"
            )
        else:
            print(
                f"[{dataset} download] saved {dl.size_bytes / 1e6:,.1f} MB -> {dl.path} "
                f"({src_idx}, {time.time() - t0:.1f}s)"
            )
    return DownloadedArchive(
        dataset=dataset,
        path=dl.path,
        size_bytes=dl.size_bytes,
        wire_bytes=dl.wire_bytes,
        sha256=dl.sha256,
        last_modified_ymd=dl.last_modified_ymd,
        source_index=src_idx,
        skipped=dl.skipped,
    )


@dataclass
class BucketFacts:
    bucket: str
    companies: int = 0
    empty_companies: int = 0
    fact_count: int = 0
    facts_by_taxonomy: dict[str, int] = field(default_factory=dict)
    columns: dict[str, list[str | None]] = field(
        default_factory=lambda: {col: [] for col in COMPANYFACTS_COLUMNS}
    )
    pages: list[int] = field(default_factory=list)
    rows_in_page: list[int] = field(default_factory=list)
    # Dates, accession numbers and forms repeat across facts: keep one copy of each distinct string per bucket.
    pool: dict[str, str] = field(default_factory=dict, repr=False)


def _append_companyfacts_payload(
    out: BucketFacts,
    payload: dict[str, Any],
    *,
    page_idx: int,
    member_cik: str | None = None,
) -> None:
    if not isinstance(payload, dict):
        raise SourceError("companyfacts member payload must be a JSON object")
    cik = normalize_cik(payload.get("cik"), fallback=member_cik)
    entity_name = _lexical(payload.get("entityName"))
    facts_root = payload.get("facts")
    if facts_root is not None and not isinstance(facts_root, dict):
        raise SourceError(f"CIK {cik}: expected 'facts' to be an object")

    pool = out.pool

    def shared(value: Any) -> str | None:
        text = _lexical(value)
        return None if text is None else pool.setdefault(text, text)

    cols = out.columns
    starts = cols["start"]
    ends = cols["end"]
    vals = cols["val"]
    accns = cols["accn"]
    fys = cols["fy"]
    fps = cols["fp"]
    forms = cols["form"]
    fileds = cols["filed"]
    frames = cols["frame"]
    concepts_col = cols["concept"]
    units_col = cols["unit"]
    taxonomies_col = cols["taxonomy"]

    member_rows = 0
    for taxonomy, concepts in (facts_root or {}).items():
        if not isinstance(concepts, dict):
            continue
        tax_rows = 0
        for concept, concept_obj in concepts.items():
            if not isinstance(concept_obj, dict):
                continue
            units_map = concept_obj.get("units")
            if not isinstance(units_map, dict):
                continue
            concept_str = str(concept)
            for unit, items in units_map.items():
                if not isinstance(items, list) or not items:
                    continue
                unit_rows = 0
                for item in items:
                    if not isinstance(item, dict):
                        continue
                    starts.append(shared(item.get("start")))
                    ends.append(shared(item.get("end")))
                    vals.append(shared(item.get("val")))
                    accns.append(shared(item.get("accn")))
                    fys.append(shared(item.get("fy")))
                    fps.append(shared(item.get("fp")))
                    forms.append(shared(item.get("form")))
                    fileds.append(shared(item.get("filed")))
                    frames.append(shared(item.get("frame")))
                    unit_rows += 1
                if unit_rows:
                    concepts_col.extend([concept_str] * unit_rows)
                    units_col.extend([str(unit)] * unit_rows)
                    tax_rows += unit_rows
        if tax_rows:
            tax_str = str(taxonomy)
            taxonomies_col.extend([tax_str] * tax_rows)
            out.facts_by_taxonomy[tax_str] = out.facts_by_taxonomy.get(tax_str, 0) + tax_rows
            member_rows += tax_rows

    out.companies += 1
    if member_rows == 0:
        out.empty_companies += 1
        return
    cols["cik"].extend([cik] * member_rows)
    cols["entity_name"].extend([entity_name] * member_rows)
    out.pages.extend([page_idx] * member_rows)
    out.rows_in_page.extend(range(member_rows))
    out.fact_count += member_rows


def flatten_companyfacts(
    payload: dict[str, Any], *, member_cik: str | None = None
) -> list[dict[str, str | None]]:
    """Flatten one parsed `CIK##########.json` companyfacts object into bronze row dictionaries."""
    bucket_code = cik_bucket(payload.get("cik") or member_cik or "0000000000")
    out = BucketFacts(bucket=bucket_code)
    _append_companyfacts_payload(out, payload, page_idx=0, member_cik=member_cik)
    cols = out.columns
    return [
        {col: cols[col][idx] for col in COMPANYFACTS_COLUMNS}
        for idx in range(out.fact_count)
    ]


def index_companyfacts_zip(
    zf: zipfile.ZipFile,
) -> tuple[dict[str, list[tuple[int, zipfile.ZipInfo, str]]], int]:
    """Group company members by 2-digit CIK bucket from the zip central directory without decompressing."""
    by_bucket: dict[str, list[tuple[int, zipfile.ZipInfo, str]]] = {b: [] for b in ALL_BUCKETS}
    total_companies = 0
    seen_ciks: set[str] = set()
    for page_idx, info in enumerate(zf.infolist()):
        parsed = parse_member_name(info.filename)
        if parsed is None:
            continue
        cik, bucket = parsed
        if cik in seen_ciks:
            raise SourceError(f"sec companyfacts: duplicate member for CIK {cik}")
        seen_ciks.add(cik)
        by_bucket[bucket].append((page_idx, info, cik))
        total_companies += 1
    if total_companies == 0:
        raise SourceError("sec companyfacts: archive contains 0 company members")
    return by_bucket, total_companies


def parse_companyfacts_bucket(
    zf: zipfile.ZipFile,
    members: list[tuple[int, zipfile.ZipInfo, str]],
    *,
    bucket: str,
) -> BucketFacts:
    """Parse all company members belonging to one CIK bucket into columnar string lists."""
    out = BucketFacts(bucket=bucket)
    for page_idx, info, member_cik in members:
        raw = zf.read(info)
        payload = parse_json_lexical(raw) if raw.strip() else {}
        _append_companyfacts_payload(out, payload, page_idx=page_idx, member_cik=member_cik)
    return out


def _join_list(value: Any) -> str | None:
    if value is None:
        return None
    if not isinstance(value, list):
        return _lexical(value)
    return ",".join(str(item) for item in value if item is not None and str(item) != "")


def parse_submission_member(
    payload: dict[str, Any], *, member_cik: str | None = None
) -> dict[str, str | None]:
    """Extract one `bronze.sec_submissions` row dictionary from a company `CIK##########.json` object."""
    if not isinstance(payload, dict):
        raise SourceError("submissions member payload must be a JSON object")
    cik = normalize_cik(payload.get("cik"), fallback=member_cik)
    former = payload.get("formerNames")
    former_json = None if former is None else json.dumps(former, ensure_ascii=False)
    return {
        "cik": cik,
        "name": _lexical(payload.get("name")),
        "entity_type": _lexical(payload.get("entityType")),
        "sic": _lexical(payload.get("sic")),
        "sic_description": _lexical(payload.get("sicDescription")),
        "tickers": _join_list(payload.get("tickers")),
        "exchanges": _join_list(payload.get("exchanges")),
        "fiscal_year_end": _lexical(payload.get("fiscalYearEnd")),
        "state_of_incorporation": _lexical(payload.get("stateOfIncorporation")),
        "category": _lexical(payload.get("category")),
        "former_names": former_json,
    }


@dataclass
class SubmissionsData:
    companies: int = 0
    paging_members_skipped: int = 0
    columns: dict[str, list[str | None]] = field(
        default_factory=lambda: {col: [] for col in SUBMISSIONS_COLUMNS}
    )
    pages: list[int] = field(default_factory=list)
    rows_in_page: list[int] = field(default_factory=list)


def parse_submissions_zip(zip_path: Path) -> SubmissionsData:
    """Parse company members of `submissions.zip` (skipping `-submissions-NNN` paging members)."""
    out = SubmissionsData()
    seen_ciks: set[str] = set()
    with zipfile.ZipFile(zip_path) as zf:
        for page_idx, info in enumerate(zf.infolist()):
            if is_paging_member(info.filename):
                out.paging_members_skipped += 1
                continue
            parsed = parse_member_name(info.filename)
            if parsed is None:
                continue
            member_cik, _ = parsed
            raw = zf.read(info)
            if not raw.strip():
                raise SourceError(f"sec submissions: empty company member {info.filename}")
            payload = parse_json_lexical(raw)
            row = parse_submission_member(payload, member_cik=member_cik)
            cik = row["cik"]
            assert cik is not None
            if cik in seen_ciks:
                raise SourceError(f"sec submissions: duplicate member for CIK {cik}")
            seen_ciks.add(cik)
            for col in SUBMISSIONS_COLUMNS:
                out.columns[col].append(row[col])
            out.pages.append(page_idx)
            out.rows_in_page.append(0)
            out.companies += 1
    if out.companies == 0:
        raise SourceError("sec submissions: archive contains 0 company members")
    return out


def newest_local_archive(landing_dir: Path = DEFAULT_SEC_LANDING_DIR) -> Path:
    """Return the newest `submissions.zip` on disk; the `submissions` dataset downloads it."""
    folder = resolve_landing_dir(landing_dir) / SUBMISSIONS_DATASET
    archives = sorted(p for p in folder.glob(f"*/{SUBMISSIONS_DATASET}.zip") if re.fullmatch(r"\d{8}", p.parent.name))
    if not archives:
        raise SourceError(f"no submissions archive in {folder}; run `ingest sec --datasets submissions` first")
    return archives[-1]


@dataclass
class NonrelianceData:
    members: int = 0
    notices: int = 0
    columns: dict[str, list[str | None]] = field(default_factory=lambda: {col: [] for col in NONRELIANCE_COLUMNS})
    pages: list[int] = field(default_factory=list)
    rows_in_page: list[int] = field(default_factory=list)


def parse_nonreliance_zip(zip_path: Path) -> NonrelianceData:
    """Collect every 8-K and 8-K/A with item 4.02 from the filing lists of `submissions.zip`, older pages included."""
    out = NonrelianceData()
    with zipfile.ZipFile(zip_path) as zf:
        for page_idx, info in enumerate(zf.infolist()):
            found = re.match(r"^CIK(\d{10})(?:-submissions-\d+)?\.json$", info.filename.rsplit("/", 1)[-1])
            if found is None:
                continue
            out.members += 1
            raw = zf.read(info)
            if NONRELIANCE_ITEM.encode() not in raw:
                continue
            payload = parse_json_lexical(raw)
            filings = payload["filings"]["recent"] if "filings" in payload else payload
            rows = zip(filings["accessionNumber"], filings["form"], filings["filingDate"], filings["items"], strict=True)
            row_in_page = 0
            for accn, form, filed, items in rows:
                if form not in ("8-K", "8-K/A") or NONRELIANCE_ITEM not in (items or "").split(","):
                    continue
                for col, value in zip(NONRELIANCE_COLUMNS, (found.group(1), accn, form, filed, items), strict=True):
                    out.columns[col].append(value)
                out.pages.append(page_idx)
                out.rows_in_page.append(row_in_page)
                row_in_page += 1
                out.notices += 1
    if out.members == 0:
        raise SourceError("sec nonreliance: archive contains 0 company members")
    return out
