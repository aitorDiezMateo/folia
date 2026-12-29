from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal

from backend.db.models import PaperOut, PaperUpdate
from backend.db.repositories import Repository
from backend.discover.clients import (
    SourceError,
    get_openalex_graph,
    get_openalex_work,
    get_semantic_scholar_graph,
    get_semantic_scholar_paper,
    lookup_crossref_doi,
    lookup_unpaywall_pdfs,
    search_arxiv,
    search_openalex,
    search_semantic_scholar,
)
from backend.discover.merger import (
    annotate_library_matches,
    find_library_paper_match,
    infer_pdf_source,
    merge_candidates,
    normalize_arxiv_id,
    normalize_doi,
)
from backend.ingestion.metadata import build_csl_json, download_pdf, titles_match
from backend.ingestion.parser import ParsedDocument, parse_pdf
from backend.llm.generators import (
    generate_short_summary,
    plan_discover_queries,
    rerank_discover_candidates,
)
from backend.llm.providers import LLMRouter
from backend.rag.engine import HybridRAGEngine

logger = logging.getLogger(__name__)

ALL_SOURCES = ("openalex", "semantic_scholar", "arxiv")
SEARCH_CACHE_TTL_SECONDS = 86400  # 24 hours
GRAPH_CACHE_TTL_SECONDS = 604800  # 7 days
UNPAYWALL_CACHE_TTL_SECONDS = 604800  # 7 days

_ARXIV_DOI_RE = re.compile(r"10\.48550/arxiv\.(\d{4}\.\d{4,5}(?:v\d+)?)", re.IGNORECASE)
_BARE_S2_ID_RE = re.compile(r"^[0-9a-f]{40}$", re.IGNORECASE)
_OPENALEX_ID_RE = re.compile(r"^(?:https?://openalex\.org/)?(W\d+)$", re.IGNORECASE)


def _hash_cache_key(prefix: str, payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return f"{prefix}:{hashlib.sha256(encoded).hexdigest()}"


def _academic_cfg(repo: Repository) -> dict[str, Any]:
    cfg = repo.get_all_settings().get("academic_search") or {}
    return {
        "openalex_key": str((cfg.get("openalex") or {}).get("api_key") or "").strip(),
        "s2_key": str((cfg.get("semantic_scholar") or {}).get("api_key") or "").strip(),
        "crossref_email": str(cfg.get("crossref_email") or "").strip(),
        "unpaywall_enabled": bool(cfg.get("unpaywall_enabled", True)),
    }


def detect_direct_identifier(query: str) -> tuple[Literal["doi", "arxiv", ""], str]:
    raw = (query or "").strip()
    if not raw or " " in raw:
        return "", ""
    if match := _ARXIV_DOI_RE.search(raw):
        norm = normalize_arxiv_id(match.group(1))
        if norm:
            return "arxiv", norm
    if raw.lower().startswith(("10.", "doi:")) or "doi.org/" in raw.lower():
        if norm := normalize_doi(raw):
            return "doi", norm
    if (
        raw.lower().startswith("arxiv:")
        or "arxiv.org/" in raw.lower()
        or re.match(r"^\d{4}\.\d{4,5}(?:v\d+)?$", raw)
    ):
        if norm := normalize_arxiv_id(raw):
            return "arxiv", norm
    return "", ""


def _parse_graph_ref(paper_ref: str) -> dict[str, str]:
    raw = (paper_ref or "").strip()
    out = {"doi": "", "arxiv_id": "", "s2_paper_id": "", "openalex_id": ""}
    if not raw:
        return out
    if match := _ARXIV_DOI_RE.search(raw):
        out["arxiv_id"] = normalize_arxiv_id(match.group(1))
        return out
    if match := _OPENALEX_ID_RE.match(raw):
        out["openalex_id"] = match.group(1).upper()
        return out
    if _BARE_S2_ID_RE.match(raw):
        out["s2_paper_id"] = raw.lower()
        return out
    if raw.upper().startswith("DOI:"):
        out["doi"] = normalize_doi(raw[4:])
        return out
    if raw.upper().startswith("ARXIV:"):
        out["arxiv_id"] = normalize_arxiv_id(raw[6:])
        return out
    if doi := normalize_doi(raw):
        out["doi"] = doi
        return out
    if arxiv_id := normalize_arxiv_id(raw):
        out["arxiv_id"] = arxiv_id
        return out
    return out


def _annotate_live(
    repo: Repository, candidates: list[dict[str, Any]], project_id: str | None
) -> list[dict[str, Any]]:
    library_papers = repo.list_papers(project_id=project_id)
    return annotate_library_matches(candidates, library_papers)


def _strip_library_flags(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{**c, "in_library": False, "library_paper_id": None} for c in candidates]


async def _run_source_queries(
    source: str,
    queries: list[str],
    *,
    ac: dict[str, Any],
    year_from: int | None,
    year_to: int | None,
    open_access_only: bool,
    sort: str,
    limit: int,
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    items: list[dict[str, Any]] = []
    last_err: SourceError | None = None
    query_limit = queries[:2] if source == "semantic_scholar" else queries[:3]
    per_query = max(1, min(int(limit), 50))

    for q in query_limit:
        try:
            if source == "openalex":
                batch = await search_openalex(
                    q,
                    api_key=ac["openalex_key"],
                    mailto=ac["crossref_email"],
                    year_from=year_from,
                    year_to=year_to,
                    open_access_only=open_access_only,
                    sort=sort,
                    limit=per_query,
                    timeout=10.0,
                )
            elif source == "semantic_scholar":
                batch = await search_semantic_scholar(
                    q,
                    api_key=ac["s2_key"],
                    year_from=year_from,
                    year_to=year_to,
                    open_access_only=open_access_only,
                    limit=per_query,
                    timeout=10.0,
                )
            else:
                batch = await search_arxiv(
                    q,
                    year_from=year_from,
                    year_to=year_to,
                    sort=sort,
                    limit=per_query,
                    timeout=10.0,
                )
            items.extend(batch)
        except SourceError as exc:
            last_err = exc
            if exc.status in ("rate_limited", "timeout"):
                break
        except Exception as exc:
            last_err = SourceError("error", f"{source} failed ({type(exc).__name__})")

    if items:
        message = last_err.message if last_err else ""
        return source, items, {"status": "ok", "count": len(items), "message": message}
    if last_err:
        return source, [], {"status": last_err.status, "count": 0, "message": last_err.message}
    return source, [], {"status": "ok", "count": 0, "message": ""}


async def _run_direct_identifier_lookup(
    source: str,
    id_kind: Literal["doi", "arxiv"],
    id_val: str,
    *,
    ac: dict[str, Any],
) -> tuple[str, list[dict[str, Any]], dict[str, Any]]:
    try:
        item: dict[str, Any] | None = None
        items: list[dict[str, Any]] = []
        if source == "openalex":
            item = await get_openalex_work(
                id_val, api_key=ac["openalex_key"], mailto=ac["crossref_email"], timeout=10.0
            )
        elif source == "semantic_scholar":
            ref = f"DOI:{id_val}" if id_kind == "doi" else f"ARXIV:{id_val}"
            item = await get_semantic_scholar_paper(ref, api_key=ac["s2_key"], timeout=10.0)
        elif source == "arxiv":
            if id_kind == "arxiv":
                items = await search_arxiv(id_val, limit=1, timeout=10.0)
            else:
                return source, [], {"status": "skipped", "count": 0, "message": ""}
        if item:
            items = [item]
        return source, items, {"status": "ok", "count": len(items), "message": ""}
    except SourceError as exc:
        return source, [], {"status": exc.status, "count": 0, "message": exc.message}
    except Exception as exc:
        return source, [], {"status": "error", "count": 0, "message": f"{type(exc).__name__}"}


def _filter_candidates(
    candidates: list[dict[str, Any]],
    *,
    year_from: int | None,
    year_to: int | None,
    open_access_only: bool,
) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for cand in candidates:
        yr = cand.get("year")
        if year_from is not None and (yr is None or int(yr) < year_from):
            continue
        if year_to is not None and (yr is None or int(yr) > year_to):
            continue
        if open_access_only and not (cand.get("open_access") or cand.get("pdf_urls")):
            continue
        out.append(cand)
    return out


def _sort_candidates(candidates: list[dict[str, Any]], sort: str) -> list[dict[str, Any]]:
    if sort == "citations":
        return sorted(
            candidates,
            key=lambda c: (-(int(c.get("citation_count") or 0)), -(int(c.get("year") or 0))),
        )
    if sort == "recent":
        return sorted(
            candidates,
            key=lambda c: (-(int(c.get("year") or 0)), -(int(c.get("citation_count") or 0))),
        )
    return candidates


async def search_papers(
    repo: Repository,
    llm_router: LLMRouter,
    *,
    query: str,
    mode: Literal["ai", "keyword", "direct"] = "ai",
    project_id: str | None = None,
    sources: list[str] | None = None,
    year_from: int | None = None,
    year_to: int | None = None,
    open_access_only: bool = False,
    sort: Literal["relevance", "citations", "recent"] = "relevance",
    limit: int = 20,
    rerank: bool = True,
    language: str = "en",
    force_refresh: bool = False,
) -> dict[str, Any]:
    clean_query = re.sub(r"\s+", " ", (query or "")).strip()
    if not clean_query:
        raise ValueError("Query must not be empty")
    lang = "es" if str(language).startswith("es") else "en"
    capped_limit = max(1, min(int(limit), 50))
    selected = list(dict.fromkeys(s for s in (sources or ALL_SOURCES) if s in ALL_SOURCES))
    if not selected:
        selected = list(ALL_SOURCES)

    effective_mode = "ai" if mode == "ai" else "direct"
    cache_key = _hash_cache_key(
        "search",
        {
            "v": 1,
            "query": clean_query.lower(),
            "mode": effective_mode,
            "sources": sorted(selected),
            "year_from": year_from,
            "year_to": year_to,
            "open_access_only": bool(open_access_only),
            "sort": sort,
            "limit": capped_limit,
            "rerank": bool(rerank) if effective_mode == "ai" else False,
            "language": lang,
        },
    )

    if not force_refresh:
        cached = repo.get_discover_cache(cache_key)
        if cached is not None:
            return {
                **cached,
                "mode": mode,
                "cached": True,
                "candidates": _annotate_live(repo, cached.get("candidates") or [], project_id),
            }

    ac = _academic_cfg(repo)
    id_kind, id_val = detect_direct_identifier(clean_query)
    source_status: dict[str, dict[str, Any]] = {
        s: {"status": "skipped", "count": 0, "message": ""} for s in ALL_SOURCES
    }
    raw_items: list[dict[str, Any]] = []

    if id_kind:
        plan: dict[str, Any] = {
            "queries": [id_val],
            "year_from": year_from,
            "year_to": year_to,
            "open_access_only": bool(open_access_only),
            "intent_summary": f"Direct {id_kind.upper()} lookup: {id_val}",
            "generated_by": "direct",
        }
        eff_year_from = year_from
        eff_year_to = year_to
        eff_oa = bool(open_access_only)
        tasks = [
            _run_direct_identifier_lookup(src, id_kind, id_val, ac=ac) for src in selected
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for src, res in zip(selected, results, strict=True):
            if isinstance(res, BaseException):
                source_status[src] = {"status": "error", "count": 0, "message": str(res)[:200]}
                continue
            name, items, status_info = res
            raw_items.extend(items)
            source_status[name] = status_info
        if id_kind == "doi":
            crossref_hit = await lookup_crossref_doi(id_val, email=ac["crossref_email"])
            if crossref_hit:
                raw_items.append(crossref_hit)
    else:
        if mode == "ai":
            plan = await plan_discover_queries(llm_router, clean_query, language=lang)
            eff_year_from = year_from if year_from is not None else plan.get("year_from")
            eff_year_to = year_to if year_to is not None else plan.get("year_to")
            eff_oa = True if open_access_only else bool(plan.get("open_access_only", False))
            plan = {
                **plan,
                "year_from": eff_year_from,
                "year_to": eff_year_to,
                "open_access_only": eff_oa,
            }
            queries = [q for q in (plan.get("queries") or []) if q.strip()][:3] or [clean_query]
        else:
            eff_year_from = year_from
            eff_year_to = year_to
            eff_oa = bool(open_access_only)
            queries = [clean_query]
            plan = {
                "queries": queries,
                "year_from": eff_year_from,
                "year_to": eff_year_to,
                "open_access_only": eff_oa,
                "intent_summary": "",
                "generated_by": "direct",
            }

        tasks = [
            _run_source_queries(
                src,
                queries,
                ac=ac,
                year_from=eff_year_from,
                year_to=eff_year_to,
                open_access_only=eff_oa,
                sort=sort,
                limit=capped_limit,
            )
            for src in selected
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for src, res in zip(selected, results, strict=True):
            if isinstance(res, BaseException):
                source_status[src] = {"status": "error", "count": 0, "message": str(res)[:200]}
                continue
            name, items, status_info = res
            raw_items.extend(items)
            source_status[name] = status_info

    total_before_dedup = len(raw_items)
    candidates = merge_candidates(raw_items)
    candidates = _filter_candidates(
        candidates,
        year_from=eff_year_from,
        year_to=eff_year_to,
        open_access_only=eff_oa,
    )
    candidates = _sort_candidates(candidates, sort)

    reranked_by = ""
    if mode == "ai" and rerank and candidates and not id_kind:
        candidates, reranked_by = await rerank_discover_candidates(
            llm_router, clean_query, candidates, language=lang
        )
        if sort == "relevance" and reranked_by:
            candidates = sorted(
                candidates,
                key=lambda c: (
                    c.get("relevance_score") is None,
                    -(float(c["relevance_score"]) if c.get("relevance_score") is not None else 0.0),
                    -(int(c.get("citation_count") or 0)),
                ),
            )

    candidates = candidates[:capped_limit]
    payload: dict[str, Any] = {
        "query": clean_query,
        "mode": mode,
        "cached": False,
        "plan": plan,
        "source_status": source_status,
        "candidates": _strip_library_flags(candidates),
        "total_before_dedup": total_before_dedup,
        "reranked_by": reranked_by,
    }
    if any(info["status"] == "ok" for info in source_status.values()):
        repo.set_discover_cache(cache_key, "search", payload, SEARCH_CACHE_TTL_SECONDS)

    return {
        **payload,
        "candidates": _annotate_live(repo, candidates, project_id),
    }


def _seed_out(raw: dict[str, Any] | None, fallback: dict[str, str]) -> dict[str, str]:
    src = raw or {}
    return {
        "title": str(src.get("title") or fallback.get("title") or ""),
        "doi": normalize_doi(src.get("doi")) or fallback.get("doi", ""),
        "arxiv_id": normalize_arxiv_id(src.get("arxiv_id")) or fallback.get("arxiv_id", ""),
        "s2_paper_id": str(src.get("s2_paper_id") or fallback.get("s2_paper_id") or ""),
        "openalex_id": str(src.get("openalex_id") or fallback.get("openalex_id") or ""),
    }


async def explore_graph(
    repo: Repository,
    *,
    paper_ref: str = "",
    library_paper_id: str | None = None,
    title: str = "",
    relation: Literal["citations", "references", "related"] = "citations",
    project_id: str | None = None,
    limit: int = 20,
    force_refresh: bool = False,
) -> dict[str, Any]:
    capped_limit = max(1, min(int(limit), 50))
    seed_hint = _parse_graph_ref(paper_ref)
    seed_hint["title"] = (title or "").strip()

    if library_paper_id:
        paper = repo.get_paper(library_paper_id)
        if not paper:
            raise LookupError("Library paper not found")
        seed_hint["doi"] = normalize_doi(paper.doi) or seed_hint["doi"]
        seed_hint["arxiv_id"] = normalize_arxiv_id(paper.arxiv_id) or seed_hint["arxiv_id"]
        seed_hint["title"] = paper.title or seed_hint["title"]

    if not any(seed_hint.values()):
        raise ValueError("Provide paper_ref, library_paper_id, or title")

    cache_key = _hash_cache_key(
        "graph",
        {
            "v": 1,
            "doi": seed_hint["doi"],
            "arxiv_id": seed_hint["arxiv_id"],
            "s2_paper_id": seed_hint["s2_paper_id"],
            "openalex_id": seed_hint["openalex_id"],
            "title": seed_hint["title"].lower(),
            "relation": relation,
            "limit": capped_limit,
        },
    )
    if not force_refresh:
        cached = repo.get_discover_cache(cache_key)
        if cached is not None:
            return {
                **cached,
                "cached": True,
                "candidates": _annotate_live(repo, cached.get("candidates") or [], project_id),
            }

    ac = _academic_cfg(repo)
    s2_ref = (
        f"DOI:{seed_hint['doi']}"
        if seed_hint["doi"]
        else f"ARXIV:{seed_hint['arxiv_id']}"
        if seed_hint["arxiv_id"]
        else seed_hint["s2_paper_id"]
    )
    oa_ref = (
        seed_hint["openalex_id"]
        or seed_hint["doi"]
        or seed_hint["arxiv_id"]
        or seed_hint["title"]
    )
    seed_raw: dict[str, Any] | None = None
    items: list[dict[str, Any]] = []
    source_used = "openalex" if relation == "citations" else "semantic_scholar"
    warning = ""
    s2_failed = False
    oa_succeeded = False
    oa_failed = False

    async def _try_openalex() -> bool:
        nonlocal seed_raw, items, source_used, warning, oa_succeeded, oa_failed
        if not oa_ref:
            return False
        try:
            oa_seed, oa_items = await get_openalex_graph(
                oa_ref,
                relation,
                title=seed_hint["title"],
                api_key=ac["openalex_key"],
                mailto=ac["crossref_email"],
                limit=capped_limit,
                timeout=10.0,
            )
            oa_succeeded = True
            if oa_items or not seed_raw:
                seed_raw = oa_seed or seed_raw
                items = oa_items
                source_used = "openalex"
                if s2_failed:
                    warning = "Semantic Scholar unavailable; showing OpenAlex results."
                else:
                    warning = ""
            return bool(oa_items)
        except SourceError as exc:
            oa_failed = True
            if s2_failed:
                warning = f"Semantic Scholar and OpenAlex unavailable ({exc.message})."
            elif relation == "citations":
                warning = f"OpenAlex unavailable ({exc.message}); trying Semantic Scholar."
            elif not warning:
                warning = f"OpenAlex fallback unavailable ({exc.message})."
            return False
        except Exception as exc:
            oa_failed = True
            if s2_failed:
                warning = f"Semantic Scholar and OpenAlex failed ({type(exc).__name__})."
            elif relation == "citations":
                warning = f"OpenAlex failed ({type(exc).__name__}); trying Semantic Scholar."
            return False

    async def _try_s2() -> bool:
        nonlocal seed_raw, items, source_used, warning, s2_failed, s2_ref
        try:
            if not s2_ref and seed_hint["title"]:
                hits = await search_semantic_scholar(
                    seed_hint["title"], api_key=ac["s2_key"], limit=1, timeout=10.0
                )
                if hits and titles_match(seed_hint["title"], hits[0]["title"]):
                    s2_ref = hits[0].get("s2_paper_id") or ""
            if s2_ref:
                s2_seed, s2_items = await get_semantic_scholar_graph(
                    s2_ref,
                    relation,
                    api_key=ac["s2_key"],
                    limit=capped_limit,
                    timeout=10.0,
                )
                if s2_items or not seed_raw:
                    seed_raw = s2_seed or seed_raw
                    items = s2_items
                    source_used = "semantic_scholar"
                    if oa_failed:
                        warning = "OpenAlex unavailable; showing Semantic Scholar results."
                    else:
                        warning = ""
                return bool(s2_items)
            return False
        except SourceError as exc:
            s2_failed = True
            if oa_failed:
                warning = f"OpenAlex and Semantic Scholar unavailable ({exc.message})."
            elif relation != "citations":
                warning = f"Semantic Scholar unavailable ({exc.message}); trying OpenAlex."
            return False
        except Exception as exc:
            s2_failed = True
            if oa_failed:
                warning = f"OpenAlex and Semantic Scholar failed ({type(exc).__name__})."
            elif relation != "citations":
                warning = f"Semantic Scholar failed ({type(exc).__name__}); trying OpenAlex."
            return False

    if relation == "citations":
        # OpenAlex sorts citing papers by citation count, surfacing seminal works first.
        if not await _try_openalex():
            await _try_s2()
    else:
        if not await _try_s2():
            await _try_openalex()

    candidates = merge_candidates(items)
    if relation in ("citations", "references"):
        candidates = sorted(
            candidates,
            key=lambda c: (-(int(c.get("citation_count") or 0)), -(int(c.get("year") or 0))),
        )
    candidates = candidates[:capped_limit]
    payload: dict[str, Any] = {
        "seed": _seed_out(seed_raw, seed_hint),
        "relation": relation,
        "source": source_used,
        "cached": False,
        "candidates": _strip_library_flags(candidates),
        "warning": warning,
    }
    if (not s2_failed and seed_raw is not None) or oa_succeeded:
        repo.set_discover_cache(cache_key, "graph", payload, GRAPH_CACHE_TTL_SECONDS)

    return {
        **payload,
        "candidates": _annotate_live(repo, candidates, project_id),
    }


async def _get_unpaywall_cached(repo: Repository, doi: str, email: str) -> list[str]:
    norm_doi = normalize_doi(doi)
    if not norm_doi or not email.strip():
        return []
    cache_key = f"unpaywall:{norm_doi}"
    cached = repo.get_discover_cache(cache_key)
    if cached is not None and isinstance(cached.get("pdf_urls"), list):
        return [str(u) for u in cached["pdf_urls"] if str(u).strip()]
    urls = await lookup_unpaywall_pdfs(norm_doi, email, timeout=8.0)
    repo.set_discover_cache(cache_key, "unpaywall", {"pdf_urls": urls}, UNPAYWALL_CACHE_TTL_SECONDS)
    return urls


async def import_discover_candidate(
    repo: Repository,
    rag: HybridRAGEngine,
    project_id: str,
    candidate: dict[str, Any],
    *,
    llm_router_factory: Callable[[Repository, str], LLMRouter],
    lang_resolver: Callable[[Repository], tuple[str, bool]],
    papers_dir_fn: Callable[[Repository, str], Path],
    extract_metadata_fn: Callable[..., Awaitable[tuple[dict[str, Any], str, list[str]]]],
    index_paper_fn: Callable[..., Awaitable[PaperOut]],
    create_fallback_pdf_fn: Callable[[Path, str, list[str], str, str], None],
    metadata_only_tag: str,
    placeholder_note: str,
) -> dict[str, Any]:
    existing = find_library_paper_match(candidate, repo.list_papers(project_id=project_id))
    if existing:
        return {
            "paper": existing.model_dump(),
            "pdf_downloaded": metadata_only_tag not in existing.tags,
            "pdf_source": "none",
            "already_existed": True,
        }

    title = re.sub(r"\s+", " ", str(candidate.get("title") or "")).strip() or "Untitled Paper"
    authors = [str(a).strip() for a in (candidate.get("authors") or []) if str(a).strip()]
    year = candidate.get("year")
    doi = normalize_doi(candidate.get("doi"))
    arxiv_id = normalize_arxiv_id(candidate.get("arxiv_id"))
    venue = str(candidate.get("venue") or "").strip() or ("arXiv" if arxiv_id else "")
    abstract = str(candidate.get("abstract") or "").strip()
    sources = [str(s).strip() for s in (candidate.get("sources") or []) if str(s).strip()]

    ordered_urls: list[tuple[str, str]] = []
    seen_urls: set[str] = set()

    def push_url(url: str, label: str) -> None:
        cleaned = str(url or "").strip()
        if cleaned.lower().startswith(("http://", "https://")) and cleaned not in seen_urls:
            seen_urls.add(cleaned)
            ordered_urls.append((cleaned, label))

    if arxiv_id:
        push_url(f"https://arxiv.org/pdf/{arxiv_id}.pdf", "arxiv")
    for url in candidate.get("pdf_urls") or []:
        push_url(str(url), infer_pdf_source(str(url), sources))

    paper_id = str(uuid.uuid4())
    slug = re.sub(r"[^A-Za-z0-9]+", "_", title[:40]).strip("_") or "paper"
    dest_path = papers_dir_fn(repo, project_id) / f"{paper_id[:8]}_{slug}.pdf"

    parsed: ParsedDocument | None = None
    pdf_source = "none"
    for url, label in ordered_urls:
        if await download_pdf(url, dest_path):
            try:
                parsed = parse_pdf(dest_path)
                pdf_source = label
                break
            except Exception as exc:
                logger.warning("Downloaded Discover PDF could not be parsed (%s): %s", url, exc)
                dest_path.unlink(missing_ok=True)

    ac = _academic_cfg(repo)
    if not parsed and doi and ac["unpaywall_enabled"] and ac["crossref_email"]:
        unpaywall_urls = await _get_unpaywall_cached(repo, doi, ac["crossref_email"])
        for url in unpaywall_urls:
            if url in seen_urls:
                continue
            seen_urls.add(url)
            if await download_pdf(url, dest_path):
                try:
                    parsed = parse_pdf(dest_path)
                    pdf_source = "unpaywall"
                    break
                except Exception as exc:
                    logger.warning("Unpaywall PDF could not be parsed (%s): %s", url, exc)
                    dest_path.unlink(missing_ok=True)

    llm_router = llm_router_factory(repo, paper_id)
    lang, _ = lang_resolver(repo)
    tags: list[str] = []

    if parsed:
        extracted, short_summary, tags = await extract_metadata_fn(
            llm_router,
            parsed,
            dest_path.name,
            lang,
            resolve_remote=False,
            doi=doi,
            arxiv_id=arxiv_id,
        )
        # Preserve verified registry metadata from Discover candidate; PDF fills gaps.
        title = str(candidate.get("title") or "").strip() or extracted["title"]
        authors = authors or extracted["authors"]
        year = year or extracted["year"]
        venue = venue or extracted["venue"]
        abstract = abstract or extracted["abstract"]
        doi = doi or normalize_doi(extracted["doi"])
        arxiv_id = arxiv_id or normalize_arxiv_id(extracted["arxiv_id"])
        sections, references = parsed.sections, parsed.references
        page_count, markdown = parsed.page_count, parsed.full_markdown
        pdf_downloaded = True
    else:
        extra = f"DOI: {doi}" if doi else (f"arXiv: {arxiv_id}" if arxiv_id else "")
        create_fallback_pdf_fn(dest_path, title, authors, abstract, extra)
        tags = [metadata_only_tag]
        body = abstract or f"{title}\n\n{', '.join(authors)}\n\n{placeholder_note}"
        sections = [
            {
                "section_key": "sec-1",
                "title": "Abstract",
                "level": 1,
                "page_start": 1,
                "page_end": 1,
                "content": body,
            }
        ]
        references, page_count = [], 1
        markdown = f"# {title}\n\n## Abstract\n\n{body}"
        short_summary = await generate_short_summary(
            llm_router, title=title, abstract=abstract, markdown=markdown, language=lang
        )
        pdf_downloaded = False
        pdf_source = "none"

    paper = repo.create_paper(
        paper_id=paper_id,
        project_id=project_id,
        title=title,
        authors=authors,
        year=year,
        doi=doi,
        arxiv_id=arxiv_id,
        venue=venue,
        abstract=abstract,
        csl_json=build_csl_json(
            title=title,
            authors=authors,
            year=year,
            doi=doi,
            arxiv_id=arxiv_id,
            venue=venue,
            abstract=abstract,
        ),
        file_path=str(dest_path),
        short_summary=short_summary,
        page_count=page_count,
        parsed_markdown=markdown,
        is_indexed=False,
    )
    if tags:
        repo.update_paper(paper.id, PaperUpdate(tags=tags))
    indexed = await index_paper_fn(repo, rag, paper, sections, references)
    return {
        "paper": indexed.model_dump(),
        "pdf_downloaded": pdf_downloaded,
        "pdf_source": pdf_source,
        "already_existed": False,
    }
