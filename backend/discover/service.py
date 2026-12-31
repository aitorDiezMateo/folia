from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import re
import unicodedata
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
    get_semantic_scholar_recommendations,
    lookup_crossref_doi,
    lookup_unpaywall_pdfs,
    search_arxiv,
    search_openalex,
    search_semantic_scholar,
    search_semantic_scholar_snippets,
)
from backend.discover.merger import (
    annotate_library_matches,
    find_library_paper_match,
    infer_pdf_source,
    merge_candidates,
    normalize_arxiv_id,
    normalize_doi,
)
from backend.ingestion.metadata import build_csl_json, discard_on_error, download_pdf, titles_match
from backend.ingestion.parser import ParsedDocument, clean_extracted_text, parse_pdf
from backend.llm.generators import (
    analyze_and_rerank_discover_candidates,
    explain_project_recommendations,
    generate_short_summary,
    plan_discover_queries,
    plan_project_recommendations,
)
from backend.llm.providers import LLMRouter
from backend.rag.engine import HybridRAGEngine

logger = logging.getLogger(__name__)

ALL_SOURCES = ("openalex", "semantic_scholar", "arxiv")
SEARCH_CACHE_TTL_SECONDS = 86400  # 24 hours
RECOMMEND_CACHE_TTL_SECONDS = 86400  # 24 hours
GRAPH_CACHE_TTL_SECONDS = 604800  # 7 days
UNPAYWALL_CACHE_TTL_SECONDS = 604800  # 7 days

_MEANINGFUL_STOPWORDS = frozenset(
    {
        "para",
        "como",
        "sobre",
        "entre",
        "desde",
        "hasta",
        "donde",
        "cuando",
        "porque",
        "estos",
        "estas",
        "ellos",
        "ellas",
        "tiene",
        "tienen",
        "puede",
        "pueden",
        "hacer",
        "hacia",
        "segun",
        "largo",
        "plazo",
        "with",
        "from",
        "that",
        "this",
        "into",
        "their",
        "there",
        "where",
        "when",
        "what",
        "which",
        "while",
        "about",
        "over",
        "under",
        "through",
        "between",
        "using",
        "used",
        "have",
        "been",
        "more",
        "most",
        "some",
        "such",
        "than",
        "then",
        "also",
        "only",
        "very",
    }
)

_BLANK_PROJECT_NAMES = frozenset({"general research", "general", "default", "investigacion general", ""})
_BLANK_PROJECT_DESCRIPTIONS = frozenset(
    {
        "",
        "default research workspace",
        "default local-first research workspace",
        "default workspace",
        "espacio de investigacion predeterminado",
    }
)
_REFERENCES_SECTION_RE = re.compile(
    r"^\s*(?:\d+\.?\s*)?(?:references|bibliography|referencias|bibliograf[ií]a|acknowledg(?:e)?ments?|agradecimientos)\b",
    re.IGNORECASE,
)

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


async def _openalex_by_meaning(query: str, **kwargs: Any) -> list[dict[str, Any]]:
    """An addition to the word search; whatever goes wrong here must not hide those results."""
    try:
        return await search_openalex(query, semantic=True, **kwargs)
    except Exception as exc:
        logger.info("OpenAlex semantic search skipped: %s", exc)
        return []


def _attach_passages(
    candidates: list[dict[str, Any]], passages: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Adds to each paper what its own full text says about the query."""
    for cand in candidates:
        own = [p for p in passages if titles_match(p["title"], cand["title"])][:2]
        if own:
            cand["passages"] = [{"text": p["text"], "section": p["section"]} for p in own]
    return candidates


async def _passages(query: str, **kwargs: Any) -> list[dict[str, Any]]:
    try:
        return await search_semantic_scholar_snippets(query, **kwargs)
    except Exception as exc:
        logger.info("Semantic Scholar passages skipped: %s", exc)
        return []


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

    by_meaning: asyncio.Task[list[dict[str, Any]]] | None = None
    if source == "openalex" and sort == "relevance" and ac["openalex_key"] and queries:
        # Without a key all programs on the network share a tiny daily quota: words only.
        by_meaning = asyncio.create_task(
            _openalex_by_meaning(
                queries[0],
                api_key=ac["openalex_key"],
                mailto=ac["crossref_email"],
                year_from=year_from,
                year_to=year_to,
                open_access_only=open_access_only,
                limit=per_query,
                timeout=10.0,
            )
        )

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
            items.extend({**item, "_rank": n} for n, item in enumerate(batch, 1))
        except SourceError as exc:
            last_err = exc
            if exc.status in ("rate_limited", "timeout"):
                break
        except Exception as exc:
            last_err = SourceError("error", f"{source} failed ({type(exc).__name__})")

    if by_meaning is not None:
        items.extend({**item, "_rank": n} for n, item in enumerate(await by_meaning, 1))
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
    # Every source orders its own list; without this, all of one came before all of the next.
    return sorted(candidates, key=lambda c: -float(c.get("rank_score") or 0.0))


def _strip_accents_lower(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).lower()


def _meaningful_tokens(text: str) -> set[str]:
    norm = _strip_accents_lower(text)
    return {tok for tok in re.findall(r"[a-z0-9]{4,}", norm) if tok not in _MEANINGFUL_STOPWORDS}


def _tokens_match(query_tokens: set[str], doc_tokens: set[str]) -> bool:
    if not query_tokens:
        return False
    hits = len(query_tokens & doc_tokens)
    n = len(query_tokens)
    if n == 1:
        return hits >= 1
    if n in (2, 3):
        return hits >= 2
    return hits >= max(3, math.ceil(n * 0.45))


async def _find_local_matches(
    repo: Repository,
    rag: HybridRAGEngine | None,
    query: str,
    *,
    extra_query: str = "",
    limit: int = 3,
) -> list[dict[str, Any]]:
    clean_q = (query or "").strip()
    if not clean_q:
        return []
    try:
        projects_by_id = {p.id: p.name for p in repo.list_projects()}
        best_by_paper: dict[str, dict[str, Any]] = {}

        # 1) Direct identifier match (DOI / arXiv ID) matches local papers deterministically.
        id_kind, id_val = detect_direct_identifier(clean_q)
        if id_kind in ("doi", "arxiv"):
            for paper in repo.list_papers():
                matched = (
                    (id_kind == "doi" and normalize_doi(paper.doi) == id_val)
                    or (id_kind == "arxiv" and normalize_arxiv_id(paper.arxiv_id) == id_val)
                )
                if not matched:
                    continue
                dedup_key = _strip_accents_lower(paper.title).strip() or paper.id
                if dedup_key not in best_by_paper:
                    best_by_paper[dedup_key] = {
                        "paper_id": paper.id,
                        "title": paper.title,
                        "year": paper.year,
                        "project_id": paper.project_id,
                        "project_name": projects_by_id.get(paper.project_id, ""),
                        "section_title": "Abstract",
                        "page_number": 1,
                        "snippet": re.sub(
                            r"\s+", " ", clean_extracted_text(paper.short_summary or paper.abstract or "")
                        ).strip()[:220],
                        "score": 1.0,
                    }

        # 2) Hybrid RAG co-search with strict lexical overlap and no References/Bibliography noise.
        if rag is not None:
            clean_extra = (extra_query or "").strip()
            hits = list(await rag.hybrid_search(query=clean_q, top_k=10, expand_window=False))
            if clean_extra and clean_extra.lower() != clean_q.lower():
                extra_hits = await rag.hybrid_search(query=clean_extra, top_k=6, expand_window=False)
                hits.extend(extra_hits)

            q_tokens = _meaningful_tokens(clean_q)
            extra_tokens = _meaningful_tokens(clean_extra) if clean_extra else set()
            paper_cache: dict[str, PaperOut | None] = {}

            for hit in hits:
                if _REFERENCES_SECTION_RE.match(hit.section_title or ""):
                    continue
                pid = hit.paper_id
                if pid not in paper_cache:
                    paper_cache[pid] = repo.get_paper(pid)
                paper = paper_cache[pid]
                if not paper:
                    continue

                doc_tokens = _meaningful_tokens(
                    f"{paper.title} {paper.abstract or ''} {hit.section_title or ''} {hit.content or ''}"
                )
                # A shared generic word is not a match: require the meaning or the key terms.
                if hit.relevance != "high" and not (
                    _tokens_match(q_tokens, doc_tokens) or _tokens_match(extra_tokens, doc_tokens)
                ):
                    continue

                score = float(hit.score or 0.0)
                dedup_key = _strip_accents_lower(paper.title).strip() or pid
                prev = best_by_paper.get(dedup_key)
                if prev is None or score > float(prev["score"]):
                    best_by_paper[dedup_key] = {
                        "paper_id": pid,
                        "title": paper.title,
                        "year": paper.year,
                        "project_id": paper.project_id,
                        "project_name": projects_by_id.get(paper.project_id, ""),
                        "section_title": str(hit.section_title or ""),
                        "page_number": int(hit.page_number or 1),
                        "snippet": re.sub(
                            r"\s+", " ", clean_extracted_text(hit.content or "")
                        ).strip()[:220],
                        "score": round(score, 4),
                    }

        ordered = sorted(best_by_paper.values(), key=lambda item: float(item["score"]), reverse=True)
        return ordered[: max(1, limit)]
    except Exception as exc:
        logger.warning("Discover local library co-search failed: %s", exc)
        return []


async def search_papers(
    repo: Repository,
    llm_router: LLMRouter,
    *,
    query: str,
    queries: list[str] | None = None,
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
    rag: HybridRAGEngine | None = None,
) -> dict[str, Any]:
    """Searches the academic sources. ``queries`` sends those exact words instead of ``query``."""
    given = [q.strip() for q in queries or [] if q.strip()][:3]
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
            "v": 4,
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
            **({"queries": given} if given else {}),
        },
    )

    if not force_refresh:
        cached = repo.get_discover_cache(cache_key)
        if cached is not None:
            cached_queries = (cached.get("plan") or {}).get("queries") or []
            local_matches = await _find_local_matches(
                repo,
                rag,
                clean_query,
                extra_query=str(cached_queries[0]) if cached_queries else "",
            )
            return {
                **cached,
                "mode": mode,
                "cached": True,
                "candidates": _annotate_live(repo, cached.get("candidates") or [], project_id),
                "local_matches": local_matches,
            }

    ac = _academic_cfg(repo)
    id_kind, id_val = detect_direct_identifier(clean_query)
    source_status: dict[str, dict[str, Any]] = {
        s: {"status": "skipped", "count": 0, "message": ""} for s in ALL_SOURCES
    }
    raw_items: list[dict[str, Any]] = []
    passages: list[dict[str, Any]] = []
    local_matches: list[dict[str, Any]] = []

    if id_kind:
        plan: dict[str, Any] = {
            "queries": [id_val],
            "concepts": [],
            "year_from": year_from,
            "year_to": year_to,
            "open_access_only": bool(open_access_only),
            "intent_summary": f"Direct {id_kind.upper()} lookup: {id_val}",
            "generated_by": "direct",
        }
        eff_year_from = year_from
        eff_year_to = year_to
        eff_oa = bool(open_access_only)
        local_task = _find_local_matches(repo, rag, clean_query, extra_query=id_val)
        source_tasks = [
            _run_direct_identifier_lookup(src, id_kind, id_val, ac=ac) for src in selected
        ]
        gathered = await asyncio.gather(local_task, *source_tasks, return_exceptions=True)
        local_res = gathered[0]
        if isinstance(local_res, list):
            local_matches = local_res
        for src, res in zip(selected, gathered[1:], strict=True):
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
            queries = given or [clean_query]
            plan = {
                "queries": queries,
                "concepts": [],
                "year_from": eff_year_from,
                "year_to": eff_year_to,
                "open_access_only": eff_oa,
                "intent_summary": "",
                "generated_by": "direct",
            }

        passages_task = asyncio.create_task(
            _passages(
                queries[0],
                api_key=ac["s2_key"] if "semantic_scholar" in selected else "",
                year_from=eff_year_from,
                year_to=eff_year_to,
                limit=30,
            )
        )
        extra_local_q = queries[0] if mode == "ai" and queries else ""
        local_task = _find_local_matches(repo, rag, clean_query, extra_query=extra_local_q)
        source_tasks = [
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
        gathered = await asyncio.gather(local_task, *source_tasks, return_exceptions=True)
        local_res = gathered[0]
        if isinstance(local_res, list):
            local_matches = local_res
        for src, res in zip(selected, gathered[1:], strict=True):
            if isinstance(res, BaseException):
                source_status[src] = {"status": "error", "count": 0, "message": str(res)[:200]}
                continue
            name, items, status_info = res
            raw_items.extend(items)
            source_status[name] = status_info
        passages = await passages_task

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
    assessment: dict[str, Any] | None = None
    if mode == "ai" and not id_kind:
        if rerank and candidates:
            candidates, reranked_by, assessment = await analyze_and_rerank_discover_candidates(
                llm_router,
                clean_query,
                candidates,
                language=lang,
                concepts=plan.get("concepts") or [],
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
        elif not candidates:
            _, reranked_by, assessment = await analyze_and_rerank_discover_candidates(
                llm_router,
                clean_query,
                [],
                language=lang,
                concepts=plan.get("concepts") or [],
            )

    candidates = _attach_passages(candidates[:capped_limit], passages)
    payload: dict[str, Any] = {
        "query": clean_query,
        "mode": mode,
        "cached": False,
        "plan": plan,
        "source_status": source_status,
        "candidates": _strip_library_flags(candidates),
        "total_before_dedup": total_before_dedup,
        "reranked_by": reranked_by,
        "assessment": assessment,
    }
    if any(info["status"] == "ok" for info in source_status.values()):
        repo.set_discover_cache(cache_key, "search", payload, SEARCH_CACHE_TTL_SECONDS)

    return {
        **payload,
        "candidates": _annotate_live(repo, candidates, project_id),
        "local_matches": local_matches,
    }


def _is_blank_starter_project(name: str, description: str, paper_count: int) -> bool:
    if paper_count > 0:
        return False
    norm_name = _strip_accents_lower(name).strip()
    norm_desc = _strip_accents_lower(description).strip()
    return norm_name in _BLANK_PROJECT_NAMES and norm_desc in _BLANK_PROJECT_DESCRIPTIONS


async def recommend_for_project(
    repo: Repository,
    llm_router: LLMRouter,
    *,
    project_id: str | None = None,
    language: str = "en",
    limit: int = 12,
    force_refresh: bool = False,
) -> dict[str, Any]:
    lang = "es" if str(language).startswith("es") else "en"
    capped_limit = max(1, min(int(limit), 30))

    if project_id:
        project = repo.get_project(project_id)
        if not project:
            raise LookupError("Project not found")
    else:
        projects = repo.list_projects()
        if not projects:
            raise LookupError("No projects found")
        project = projects[0]

    papers = repo.list_papers(project_id=project.id)
    groups = repo.list_topic_groups(project.id)

    if _is_blank_starter_project(project.name, project.description, len(papers)):
        return {
            "project_id": project.id,
            "project_name": project.name,
            "mode": "starter",
            "seed_count": 0,
            "theme_summary": "",
            "suggested_queries": [],
            "candidates": [],
            "source_status": {},
            "cached": False,
            "generated_by": "starter",
        }

    fingerprint_src = {
        "name": project.name,
        "description": project.description,
        "papers": sorted(
            (p.id, p.title, normalize_doi(p.doi), normalize_arxiv_id(p.arxiv_id), p.status)
            for p in papers
        ),
        "groups": sorted(g.name for g in groups),
    }
    fp = hashlib.sha256(
        json.dumps(fingerprint_src, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()[:16]
    cache_key = _hash_cache_key(
        "recommendations",
        {
            "v": 2,
            "project_id": project.id,
            "fingerprint": fp,
            "language": lang,
            "limit": capped_limit,
        },
    )

    if not force_refresh:
        cached = repo.get_discover_cache(cache_key)
        if cached is not None:
            live = _annotate_live(repo, cached.get("candidates") or [], project.id)
            fresh_cands = [c for c in live if not c.get("in_library")][:capped_limit]
            return {
                **cached,
                "cached": True,
                "candidates": fresh_cands,
            }

    def _seed_priority(p: PaperOut) -> tuple[int, int, int]:
        has_id = 0 if (normalize_doi(p.doi) or normalize_arxiv_id(p.arxiv_id)) else 1
        reading = 0 if p.status in ("reading", "done") else 1
        return (has_id, reading, -(int(p.year or 0)))

    seeds = sorted(papers, key=_seed_priority)[:5]
    seed_ids: list[str] = []
    for p in seeds:
        if doi := normalize_doi(p.doi):
            seed_ids.append(f"DOI:{doi}")
        elif arxiv_id := normalize_arxiv_id(p.arxiv_id):
            seed_ids.append(f"ARXIV:{arxiv_id}")

    paper_titles = [p.title for p in seeds if p.title]
    rec_mode: Literal["library_seeds", "project_profile"] = (
        "library_seeds" if papers else "project_profile"
    )
    ac = _academic_cfg(repo)

    plan = await plan_project_recommendations(
        llm_router,
        project_name=project.name,
        project_description=project.description,
        paper_titles=paper_titles,
        topic_groups=[g.name for g in groups],
        language=lang,
    )
    plan_queries = [q for q in (plan.get("queries") or []) if str(q).strip()][:2]

    source_status: dict[str, dict[str, Any]] = {}
    coros: list[tuple[str, Awaitable[Any]]] = []

    if seed_ids:
        coros.append(
            (
                "semantic_scholar",
                get_semantic_scholar_recommendations(
                    seed_ids, api_key=ac["s2_key"], limit=15, timeout=12.0
                ),
            )
        )
    for seed_paper in seeds[:2]:
        ref = normalize_doi(seed_paper.doi) or normalize_arxiv_id(seed_paper.arxiv_id)
        if ref:
            coros.append(
                (
                    "openalex_citations",
                    get_openalex_graph(
                        ref,
                        "citations",
                        title=seed_paper.title,
                        api_key=ac["openalex_key"],
                        mailto=ac["crossref_email"],
                        limit=10,
                        timeout=10.0,
                    ),
                )
            )
    for q in plan_queries:
        coros.append(
            (
                "openalex_search",
                search_openalex(
                    q,
                    api_key=ac["openalex_key"],
                    mailto=ac["crossref_email"],
                    sort="relevance",
                    limit=10,
                    timeout=10.0,
                ),
            )
        )
    if plan_queries:
        coros.append(
            (
                "arxiv_search",
                search_arxiv(plan_queries[0], sort="recent", limit=8, timeout=10.0),
            )
        )

    raw_items: list[dict[str, Any]] = []
    if coros:
        results = await asyncio.gather(*(c for _, c in coros), return_exceptions=True)
        for (label, _), res in zip(coros, results, strict=True):
            src_key = (
                "semantic_scholar"
                if label.startswith("semantic_scholar")
                else "arxiv"
                if label.startswith("arxiv")
                else "openalex"
            )
            if isinstance(res, BaseException):
                if src_key not in source_status or source_status[src_key]["status"] != "ok":
                    status_code = res.status if isinstance(res, SourceError) else "error"
                    source_status[src_key] = {
                        "status": status_code,
                        "count": 0,
                        "message": str(res)[:200],
                    }
                continue
            batch = res[1] if label == "openalex_citations" and isinstance(res, tuple) else res
            if isinstance(batch, list):
                raw_items.extend(batch)
                prev_cnt = (
                    int(source_status[src_key]["count"])
                    if src_key in source_status and source_status[src_key]["status"] == "ok"
                    else 0
                )
                source_status[src_key] = {
                    "status": "ok",
                    "count": prev_cnt + len(batch),
                    "message": "",
                }

    candidates = merge_candidates(raw_items)
    annotated = _annotate_live(repo, candidates, project.id)
    candidates = [c for c in annotated if not c.get("in_library")]

    ranked_by = plan.get("generated_by", "local-extractor")
    if candidates:
        candidates, rank_by = await explain_project_recommendations(
            llm_router,
            project_name=project.name,
            project_description=project.description,
            paper_titles=paper_titles,
            candidates=candidates,
            language=lang,
        )
        if rank_by and rank_by != "local-extractor":
            ranked_by = rank_by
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
        "project_id": project.id,
        "project_name": project.name,
        "mode": rec_mode,
        "seed_count": len(seeds),
        "theme_summary": plan.get("theme_summary", ""),
        "suggested_queries": plan.get("suggested_queries", []),
        "candidates": _strip_library_flags(candidates),
        "source_status": source_status,
        "cached": False,
        "generated_by": ranked_by,
    }
    if candidates or plan.get("suggested_queries"):
        repo.set_discover_cache(cache_key, "recommendations", payload, RECOMMEND_CACHE_TTL_SECONDS)

    return {
        **payload,
        "candidates": _annotate_live(repo, candidates, project.id),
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

    with discard_on_error(dest_path):
        parsed: ParsedDocument | None = None
        pdf_source = "none"
        for url, label in ordered_urls:
            if await download_pdf(url, dest_path):
                try:
                    parsed = await asyncio.to_thread(parse_pdf, dest_path)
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
                        parsed = await asyncio.to_thread(parse_pdf, dest_path)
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
