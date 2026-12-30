from __future__ import annotations

import hashlib
import re
from difflib import SequenceMatcher
from typing import Any, Literal
from urllib.parse import urlparse

from backend.db.models import PaperOut
from backend.ingestion.parser import is_placeholder_doi

PdfStatus = Literal["direct", "unpaywall_possible", "paywall"]

_SOURCE_ORDER = ("openalex", "semantic_scholar", "arxiv", "crossref")
_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_ARXIV_PREFIX_RE = re.compile(
    r"^(?:https?://(?:export\.)?arxiv\.org/(?:abs|pdf)/|arxiv:\s*"
    r"|(?:https?://(?:dx\.)?doi\.org/|doi:\s*)?10\.48550/arxiv\.)",
    re.IGNORECASE,
)
_ARXIV_NEW_ID_RE = re.compile(r"^(\d{4}\.\d{4,5})(?:v\d+)?$", re.IGNORECASE)
_ARXIV_OLD_ID_RE = re.compile(r"^([a-z-]+(?:\.[a-z-]+)?/\d{7})(?:v\d+)?$", re.IGNORECASE)
_TITLE_MATCH_RATIO = 0.92


def normalize_doi(doi: str | None) -> str:
    if not doi:
        return ""
    cleaned = _DOI_PREFIX_RE.sub("", str(doi).strip()).strip().rstrip(".,;").lower()
    if not cleaned or not cleaned.startswith("10.") or is_placeholder_doi(cleaned):
        return ""
    return cleaned


def normalize_arxiv_id(arxiv_id: str | None) -> str:
    if not arxiv_id:
        return ""
    cleaned = _ARXIV_PREFIX_RE.sub("", str(arxiv_id).strip()).strip()
    cleaned = re.sub(r"\.pdf$", "", cleaned, flags=re.IGNORECASE).strip()
    cleaned = re.sub(r"v\d+$", "", cleaned, flags=re.IGNORECASE).strip()
    if match := _ARXIV_NEW_ID_RE.match(cleaned):
        return match.group(1).lower()
    if match := _ARXIV_OLD_ID_RE.match(cleaned):
        return match.group(1).lower()
    return ""


def normalize_title(title: str | None) -> str:
    if not title:
        return ""
    return re.sub(r"[\W_]+", " ", str(title).lower()).strip()


def compute_pdf_status(pdf_urls: list[str], open_access: bool, doi: str) -> PdfStatus:
    if pdf_urls:
        return "direct"
    if open_access and doi:
        return "unpaywall_possible"
    return "paywall"


def make_candidate_id(
    *,
    doi: str,
    arxiv_id: str,
    s2_paper_id: str,
    openalex_id: str,
    title: str,
    year: int | None,
) -> str:
    if doi:
        return f"doi:{doi}"
    if arxiv_id:
        return f"arxiv:{arxiv_id}"
    if s2_paper_id:
        return f"s2:{s2_paper_id}"
    if openalex_id:
        return f"oa:{openalex_id}"
    digest = hashlib.sha256(f"{normalize_title(title)}|{year or ''}".encode()).hexdigest()[:16]
    return f"title:{digest}"


def _pdf_priority(url: str, origin_hint: str = "") -> int:
    host = (urlparse(url).netloc or "").lower()
    if "arxiv.org" in host:
        return 0
    if origin_hint == "arxiv":
        return 0
    if origin_hint == "semantic_scholar" or "semanticscholar.org" in host:
        return 1
    if origin_hint == "openalex" or "openalex.org" in host:
        return 2
    return 3


def infer_pdf_source(url: str, sources: list[str]) -> str:
    host = (urlparse(url).netloc or "").lower()
    if "arxiv.org" in host:
        return "arxiv"
    if "semanticscholar.org" in host:
        return "semantic_scholar"
    if "openalex.org" in host:
        return "openalex"
    if "semantic_scholar" in sources:
        return "semantic_scholar"
    if "openalex" in sources:
        return "openalex"
    if "arxiv" in sources:
        return "arxiv"
    return "openalex"


def _years_compatible(left: int | None, right: int | None) -> bool:
    if left is None or right is None:
        return True
    return abs(int(left) - int(right)) <= 1


def _titles_close(left_norm: str, right_norm: str) -> bool:
    return bool(left_norm and right_norm) and (
        left_norm == right_norm
        or SequenceMatcher(None, left_norm, right_norm).ratio() >= _TITLE_MATCH_RATIO
    )


def _merge_pdf_entries(
    existing: list[tuple[int, str]], incoming_urls: list[str], origin_hint: str
) -> list[tuple[int, str]]:
    priorities: dict[str, int] = {}
    for prio, url in existing:
        if url and (url not in priorities or prio < priorities[url]):
            priorities[url] = prio
    for raw_url in incoming_urls:
        url = str(raw_url or "").strip()
        if not url.lower().startswith(("http://", "https://")):
            continue
        if _DOI_PREFIX_RE.match(url):
            continue
        prio = _pdf_priority(url, origin_hint)
        if url not in priorities or prio < priorities[url]:
            priorities[url] = prio
    ordered = sorted(priorities.items(), key=lambda pair: pair[1])
    return [(prio, url) for url, prio in ordered]


def _merge_sources(existing: list[str], incoming: list[str]) -> list[str]:
    seen = {s for s in existing + incoming if s}
    ordered = [s for s in _SOURCE_ORDER if s in seen]
    extras = sorted(s for s in seen if s not in _SOURCE_ORDER)
    return ordered + extras


def _clean_year(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    try:
        year = int(value)
    except (TypeError, ValueError):
        return None
    return year if 1500 <= year <= 2100 else None


def _clean_int(value: Any) -> int:
    if value is None or isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


_SMALL_VENUE_WORDS = frozenset({"of", "in", "on", "for", "and", "the", "to", "a", "an", "with", "at", "by", "from"})


def _normalize_venue(venue: str) -> str:
    cleaned = re.sub(r"\s+", " ", venue or "").strip()
    if not cleaned:
        return ""
    words = cleaned.split(" ")
    if (
        len(words) >= 2
        and cleaned == cleaned.lower()
        and any(ch.isalpha() for ch in cleaned)
        and not cleaned.startswith("arxiv")
    ):
        titled: list[str] = []
        for idx, word in enumerate(words):
            if idx > 0 and word in _SMALL_VENUE_WORDS:
                titled.append(word)
            else:
                titled.append(word.capitalize())
        return " ".join(titled)
    return cleaned


def _merge_venue(current: str, incoming: str) -> str:
    cur = _normalize_venue(current)
    inc = _normalize_venue(incoming)
    if not cur:
        return inc
    if not inc:
        return cur
    if cur.lower() == "arxiv" and inc.lower() != "arxiv":
        return inc
    return cur


def merge_candidates(raw_items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicates raw paper records and merges fields into canonical DiscoverCandidate dicts."""
    merged: list[dict[str, Any]] = []
    norm_titles: list[str] = []
    pdf_buckets: list[list[tuple[int, str]]] = []
    by_doi: dict[str, int] = {}
    by_arxiv: dict[str, int] = {}
    rank_scores: list[float] = []

    for item in raw_items:
        title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()
        if not title:
            continue
        doi = normalize_doi(item.get("doi"))
        arxiv_id = normalize_arxiv_id(item.get("arxiv_id")) or normalize_arxiv_id(item.get("doi"))
        s2_id = str(item.get("s2_paper_id") or "").strip()
        oa_id = str(item.get("openalex_id") or "").strip()
        year = _clean_year(item.get("year"))
        authors = [str(a).strip() for a in (item.get("authors") or []) if str(a).strip()]
        venue = _normalize_venue(str(item.get("venue") or ""))
        abstract = str(item.get("abstract") or "").strip()
        tldr = str(item.get("tldr") or "").strip()
        citation_count = _clean_int(item.get("citation_count"))
        url = str(item.get("url") or "").strip()
        open_access = bool(item.get("open_access"))
        sources = [str(s).strip() for s in (item.get("sources") or []) if str(s).strip()]
        raw_pdfs = [str(u).strip() for u in (item.get("pdf_urls") or []) if str(u).strip()]
        origin_hint = str(item.get("_pdf_origin") or (sources[0] if len(sources) == 1 else ""))
        n_title = normalize_title(title)
        # Reciprocal rank: a paper near the top of several lists beats the top of a single one.
        rank_score = 1.0 / (10 + int(item.get("_rank") or 50))

        target_idx: int | None = None
        if doi and doi in by_doi:
            target_idx = by_doi[doi]
        elif arxiv_id and arxiv_id in by_arxiv:
            target_idx = by_arxiv[arxiv_id]
        elif n_title:
            for idx, existing_norm in enumerate(norm_titles):
                if _titles_close(n_title, existing_norm) and _years_compatible(year, merged[idx]["year"]):
                    target_idx = idx
                    break

        if target_idx is None:
            record = {
                "title": title,
                "authors": authors,
                "year": year,
                "venue": venue,
                "doi": doi,
                "arxiv_id": arxiv_id,
                "s2_paper_id": s2_id,
                "openalex_id": oa_id,
                "abstract": abstract,
                "tldr": tldr,
                "citation_count": citation_count,
                "url": url,
                "open_access": open_access,
                "sources": _merge_sources([], sources),
            }
            target_idx = len(merged)
            merged.append(record)
            norm_titles.append(n_title)
            pdf_buckets.append(_merge_pdf_entries([], raw_pdfs, origin_hint))
            rank_scores.append(rank_score)
        else:
            rank_scores[target_idx] += rank_score
            rec = merged[target_idx]
            if len(authors) > len(rec["authors"]):
                rec["authors"] = authors
            if rec["year"] is None and year is not None:
                rec["year"] = year
            rec["venue"] = _merge_venue(rec["venue"], venue)
            if not rec["doi"] and doi:
                rec["doi"] = doi
            if not rec["arxiv_id"] and arxiv_id:
                rec["arxiv_id"] = arxiv_id
            if not rec["s2_paper_id"] and s2_id:
                rec["s2_paper_id"] = s2_id
            if not rec["openalex_id"] and oa_id:
                rec["openalex_id"] = oa_id
            if len(abstract) > len(rec["abstract"]):
                rec["abstract"] = abstract
            if not rec["tldr"] and tldr:
                rec["tldr"] = tldr
            rec["citation_count"] = max(rec["citation_count"], citation_count)
            if not rec["url"] and url:
                rec["url"] = url
            rec["open_access"] = bool(rec["open_access"] or open_access)
            rec["sources"] = _merge_sources(rec["sources"], sources)
            pdf_buckets[target_idx] = _merge_pdf_entries(
                pdf_buckets[target_idx], raw_pdfs, origin_hint
            )

        rec = merged[target_idx]
        if rec["doi"]:
            by_doi[rec["doi"]] = target_idx
        if rec["arxiv_id"]:
            by_arxiv[rec["arxiv_id"]] = target_idx

    output: list[dict[str, Any]] = []
    for rec, bucket, score in zip(merged, pdf_buckets, rank_scores, strict=True):
        pdf_urls = [u for _, u in bucket]
        doi = rec["doi"]
        arxiv_id = rec["arxiv_id"]
        url = rec["url"]
        if doi and (not url or "doi.org" not in url.lower()):
            url = f"https://doi.org/{doi}"
        elif not url and arxiv_id:
            url = f"https://arxiv.org/abs/{arxiv_id}"
        elif not url and rec["openalex_id"]:
            url = f"https://openalex.org/{rec['openalex_id']}"
        output.append(
            {
                "candidate_id": make_candidate_id(
                    doi=doi,
                    arxiv_id=arxiv_id,
                    s2_paper_id=rec["s2_paper_id"],
                    openalex_id=rec["openalex_id"],
                    title=rec["title"],
                    year=rec["year"],
                ),
                "rank_score": round(score, 5),
                "title": rec["title"],
                "authors": rec["authors"],
                "year": rec["year"],
                "venue": rec["venue"],
                "doi": doi,
                "arxiv_id": arxiv_id,
                "s2_paper_id": rec["s2_paper_id"],
                "openalex_id": rec["openalex_id"],
                "abstract": rec["abstract"],
                "tldr": rec["tldr"],
                "citation_count": rec["citation_count"],
                "url": url,
                "open_access": rec["open_access"],
                "pdf_urls": pdf_urls,
                "pdf_status": compute_pdf_status(pdf_urls, rec["open_access"], doi),
                "sources": rec["sources"],
                "in_library": False,
                "library_paper_id": None,
                "relevance_score": None,
                "why_relevant": "",
            }
        )
    return output


def find_library_paper_match(
    candidate: dict[str, Any], library_papers: list[PaperOut]
) -> PaperOut | None:
    cand_doi = normalize_doi(candidate.get("doi"))
    cand_arxiv = normalize_arxiv_id(candidate.get("arxiv_id"))
    cand_title = normalize_title(candidate.get("title"))

    for paper in library_papers:
        if cand_doi and normalize_doi(paper.doi) == cand_doi:
            return paper
    for paper in library_papers:
        if cand_arxiv and normalize_arxiv_id(paper.arxiv_id) == cand_arxiv:
            return paper
    if cand_title:
        for paper in library_papers:
            if _titles_close(cand_title, normalize_title(paper.title)):
                return paper
    return None


def annotate_library_matches(
    candidates: list[dict[str, Any]], library_papers: list[PaperOut]
) -> list[dict[str, Any]]:
    by_doi: dict[str, str] = {}
    by_arxiv: dict[str, str] = {}
    titles: list[tuple[str, str]] = []
    for paper in library_papers:
        if d := normalize_doi(paper.doi):
            by_doi.setdefault(d, paper.id)
        if a := normalize_arxiv_id(paper.arxiv_id):
            by_arxiv.setdefault(a, paper.id)
        if t := normalize_title(paper.title):
            titles.append((t, paper.id))

    annotated: list[dict[str, Any]] = []
    for cand in candidates:
        matched_id: str | None = None
        cand_doi = normalize_doi(cand.get("doi"))
        cand_arxiv = normalize_arxiv_id(cand.get("arxiv_id"))
        cand_title = normalize_title(cand.get("title"))
        if cand_doi and cand_doi in by_doi:
            matched_id = by_doi[cand_doi]
        elif cand_arxiv and cand_arxiv in by_arxiv:
            matched_id = by_arxiv[cand_arxiv]
        elif cand_title:
            for lib_title, lib_id in titles:
                if _titles_close(cand_title, lib_title):
                    matched_id = lib_id
                    break
        annotated.append(
            {
                **cand,
                "in_library": matched_id is not None,
                "library_paper_id": matched_id,
            }
        )
    return annotated
