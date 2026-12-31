from __future__ import annotations

import asyncio
import logging
import re
import time
import xml.etree.ElementTree as ET
from typing import Any, Literal

import httpx

from backend.discover.merger import normalize_arxiv_id, normalize_doi
from backend.ingestion.parser import fix_mojibake

logger = logging.getLogger(__name__)

SourceStatusCode = Literal["ok", "rate_limited", "timeout", "error", "skipped"]

_S2_BASE = "https://api.semanticscholar.org"
_S2_FIELDS = "paperId,title,authors,year,venue,externalIds,abstract,tldr,url,citationCount,openAccessPdf"
# S2 /citations and /references endpoints reject ``tldr`` with HTTP 400.
_S2_GRAPH_FIELDS = "paperId,title,authors,year,venue,externalIds,abstract,url,citationCount,openAccessPdf"
_S2_CITING_FIELDS = ",".join(f"citingPaper.{f}" for f in _S2_GRAPH_FIELDS.split(","))
_S2_CITED_FIELDS = ",".join(f"citedPaper.{f}" for f in _S2_GRAPH_FIELDS.split(","))
_S2_MIN_INTERVAL = 1.05
_S2_MAX_RETRIES = 2
_S2_MAX_RETRY_WAIT = 6.0

_OA_BASE = "https://api.openalex.org"
_OA_SEARCH_SELECT = (
    "id,doi,title,authorships,publication_year,primary_location,best_oa_location,"
    "locations,open_access,cited_by_count,abstract_inverted_index,ids"
)
_OA_WORK_SELECT = f"{_OA_SEARCH_SELECT},referenced_works,related_works,cited_by_api_url"

_ARXIV_API_URL = "https://export.arxiv.org/api/query"
_ARXIV_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "arxiv": "http://arxiv.org/schemas/atom",
}

_s2_lock = asyncio.Lock()
_s2_last_request_at = 0.0

# arXiv asks for one request every three seconds.
_ARXIV_MIN_INTERVAL = 3.0
_arxiv_lock = asyncio.Lock()
_arxiv_last_request_at = 0.0
_ARXIV_STOPWORDS = frozenset(
    "a an and are as at by de del el en for from how in is la las los of on or para por que the to un una "
    "using vs what which with y".split()
)


class SourceError(RuntimeError):
    """Typed failure returned by an academic registry client."""

    def __init__(self, status: SourceStatusCode, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def _http_url(value: Any) -> str:
    url = str(value or "").strip()
    return url if url.lower().startswith(("http://", "https://")) else ""


def _short_openalex_id(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    raw = re.sub(r"^https?://openalex\.org/", "", raw, flags=re.IGNORECASE).strip()
    return raw if re.match(r"^W\d+$", raw, re.IGNORECASE) else raw


_DOI_RESOLVER_RE = re.compile(r"^https?://(?:dx\.)?doi\.org/", re.IGNORECASE)


def _dedupe_urls(urls: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for raw in urls:
        url = _http_url(raw)
        if not url or _DOI_RESOLVER_RE.match(url):
            continue
        if url not in seen:
            seen.add(url)
            out.append(url)
    return out


# ---------- Semantic Scholar ----------
def _parse_retry_after(header_value: str | None, attempt: int) -> float:
    if header_value:
        try:
            delay = float(header_value.strip())
            if delay >= 0:
                return min(_S2_MAX_RETRY_WAIT, delay)
        except ValueError:
            pass
    return min(_S2_MAX_RETRY_WAIT, 1.5 * (2**attempt))


async def _s2_throttle() -> None:
    global _s2_last_request_at
    async with _s2_lock:
        now = time.monotonic()
        wait = _S2_MIN_INTERVAL - (now - _s2_last_request_at)
        if _s2_last_request_at > 0.0 and wait > 0:
            await asyncio.sleep(wait)
        _s2_last_request_at = time.monotonic()


async def _s2_get(
    url: str,
    *,
    params: dict[str, Any],
    api_key: str = "",
    timeout: float = 10.0,
) -> dict[str, Any] | None:
    headers = {"x-api-key": api_key.strip()} if api_key.strip() else {}
    last_error: SourceError | None = None
    async with httpx.AsyncClient(timeout=timeout) as client:
        for attempt in range(_S2_MAX_RETRIES + 1):
            await _s2_throttle()
            try:
                resp = await client.get(url, params=params, headers=headers)
            except httpx.TimeoutException as exc:
                raise SourceError("timeout", f"Semantic Scholar timed out ({type(exc).__name__})") from exc
            except httpx.HTTPError as exc:
                raise SourceError("error", f"Semantic Scholar request failed ({type(exc).__name__})") from exc

            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError as exc:
                    raise SourceError("error", "Semantic Scholar returned invalid JSON") from exc
                return data if isinstance(data, dict) else None
            if resp.status_code == 404:
                return None
            if resp.status_code == 429 or resp.status_code >= 500:
                status: SourceStatusCode = "rate_limited" if resp.status_code == 429 else "error"
                last_error = SourceError(status, f"Semantic Scholar HTTP {resp.status_code}")
                if attempt < _S2_MAX_RETRIES:
                    delay = _parse_retry_after(resp.headers.get("retry-after"), attempt)
                    await asyncio.sleep(delay)
                    continue
                raise last_error
            raise SourceError("error", f"Semantic Scholar HTTP {resp.status_code}")
    if last_error:
        raise last_error
    return None


async def _s2_post(
    url: str,
    *,
    json_body: dict[str, Any],
    params: dict[str, Any] | None = None,
    api_key: str = "",
    timeout: float = 12.0,
) -> dict[str, Any] | None:
    headers = {"x-api-key": api_key.strip()} if api_key.strip() else {}
    last_error: SourceError | None = None
    async with httpx.AsyncClient(timeout=timeout) as client:
        for attempt in range(_S2_MAX_RETRIES + 1):
            await _s2_throttle()
            try:
                resp = await client.post(url, params=params, json=json_body, headers=headers)
            except httpx.TimeoutException as exc:
                raise SourceError("timeout", f"Semantic Scholar timed out ({type(exc).__name__})") from exc
            except httpx.HTTPError as exc:
                raise SourceError("error", f"Semantic Scholar request failed ({type(exc).__name__})") from exc

            if resp.status_code == 200:
                try:
                    data = resp.json()
                except ValueError as exc:
                    raise SourceError("error", "Semantic Scholar returned invalid JSON") from exc
                return data if isinstance(data, dict) else None
            if resp.status_code == 404:
                return None
            if resp.status_code == 429 or resp.status_code >= 500:
                status: SourceStatusCode = "rate_limited" if resp.status_code == 429 else "error"
                last_error = SourceError(status, f"Semantic Scholar HTTP {resp.status_code}")
                if attempt < _S2_MAX_RETRIES:
                    delay = _parse_retry_after(resp.headers.get("retry-after"), attempt)
                    await asyncio.sleep(delay)
                    continue
                raise last_error
            raise SourceError("error", f"Semantic Scholar HTTP {resp.status_code}")
    if last_error:
        raise last_error
    return None


def _s2_to_raw(data: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(data, dict):
        return None
    title = fix_mojibake(re.sub(r"\s+", " ", str(data.get("title") or "")).strip())
    if not title:
        return None
    ext = data.get("externalIds") if isinstance(data.get("externalIds"), dict) else {}
    doi = normalize_doi(ext.get("DOI"))
    arxiv_id = normalize_arxiv_id(ext.get("ArXiv"))
    oa_pdf = data.get("openAccessPdf") if isinstance(data.get("openAccessPdf"), dict) else {}
    pdf_url = _http_url(oa_pdf.get("url"))
    pdf_urls = _dedupe_urls([pdf_url])
    tldr_obj = data.get("tldr") if isinstance(data.get("tldr"), dict) else {}
    authors = [
        fix_mojibake(str(a.get("name")).strip())
        for a in (data.get("authors") or [])
        if isinstance(a, dict) and str(a.get("name") or "").strip()
    ]
    return {
        "title": title,
        "authors": authors,
        "year": data.get("year"),
        "venue": fix_mojibake(str(data.get("venue") or "").strip()),
        "doi": doi,
        "arxiv_id": arxiv_id,
        "s2_paper_id": str(data.get("paperId") or "").strip(),
        "openalex_id": "",
        "abstract": fix_mojibake(str(data.get("abstract") or "").strip()),
        "tldr": fix_mojibake(str(tldr_obj.get("text") or "").strip()),
        "citation_count": int(data.get("citationCount") or 0),
        "url": _http_url(data.get("url")) or (f"https://doi.org/{doi}" if doi else ""),
        "open_access": bool(pdf_urls),
        "pdf_urls": pdf_urls,
        "sources": ["semantic_scholar"],
        "_pdf_origin": "semantic_scholar",
    }


async def search_semantic_scholar(
    query: str,
    *,
    api_key: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    open_access_only: bool = False,
    limit: int = 20,
    timeout: float = 10.0,
) -> list[dict[str, Any]]:
    cleaned = query.strip()
    if not cleaned:
        return []
    params: dict[str, Any] = {
        "query": cleaned[:200],
        "limit": max(1, min(int(limit), 50)),
        "fields": _S2_FIELDS,
    }
    if year_from is not None or year_to is not None:
        params["year"] = f"{year_from or ''}-{year_to or ''}"
    if open_access_only:
        params["openAccessPdf"] = ""
    payload = await _s2_get(
        f"{_S2_BASE}/graph/v1/paper/search",
        params=params,
        api_key=api_key,
        timeout=timeout,
    )
    rows = (payload or {}).get("data") or []
    return [rec for row in rows if (rec := _s2_to_raw(row))]


async def search_semantic_scholar_snippets(
    query: str,
    *,
    api_key: str,
    year_from: int | None = None,
    year_to: int | None = None,
    limit: int = 20,
    timeout: float = 10.0,
) -> list[dict[str, Any]]:
    """Passages from inside open-access papers. Semantic Scholar only serves them with a key."""
    if not query.strip() or not api_key.strip():
        return []
    params: dict[str, Any] = {"query": query.strip()[:300], "limit": max(1, min(int(limit), 50))}
    if year_from is not None or year_to is not None:
        params["year"] = f"{year_from or ''}-{year_to or ''}"
    payload = await _s2_get(
        f"{_S2_BASE}/graph/v1/snippet/search", params=params, api_key=api_key, timeout=timeout
    )
    out = []
    for row in (payload or {}).get("data") or []:
        snippet, paper = row.get("snippet") or {}, row.get("paper") or {}
        text = fix_mojibake(re.sub(r"\s+", " ", str(snippet.get("text") or "")).strip())
        if text and paper.get("title"):
            out.append(
                {
                    "title": str(paper["title"]),
                    "text": text[:700],
                    "section": str(snippet.get("section") or ""),
                }
            )
    return out


async def get_semantic_scholar_paper(
    paper_ref: str,
    *,
    api_key: str = "",
    timeout: float = 10.0,
) -> dict[str, Any] | None:
    ref = paper_ref.strip()
    if not ref:
        return None
    payload = await _s2_get(
        f"{_S2_BASE}/graph/v1/paper/{ref}",
        params={"fields": _S2_FIELDS},
        api_key=api_key,
        timeout=timeout,
    )
    return _s2_to_raw(payload) if payload else None


async def get_semantic_scholar_graph(
    paper_ref: str,
    relation: Literal["citations", "references", "related"],
    *,
    api_key: str = "",
    limit: int = 20,
    timeout: float = 10.0,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    seed = await get_semantic_scholar_paper(paper_ref, api_key=api_key, timeout=timeout)
    if not seed or not seed.get("s2_paper_id"):
        return seed, []
    s2_id = seed["s2_paper_id"]
    capped = max(1, min(int(limit), 50))
    if relation == "citations":
        payload = await _s2_get(
            f"{_S2_BASE}/graph/v1/paper/{s2_id}/citations",
            params={"fields": _S2_CITING_FIELDS, "limit": capped},
            api_key=api_key,
            timeout=timeout,
        )
        rows = (payload or {}).get("data") or []
        items = [rec for row in rows if isinstance(row, dict) and (rec := _s2_to_raw(row.get("citingPaper") or {}))]
        return seed, items
    if relation == "references":
        payload = await _s2_get(
            f"{_S2_BASE}/graph/v1/paper/{s2_id}/references",
            params={"fields": _S2_CITED_FIELDS, "limit": capped},
            api_key=api_key,
            timeout=timeout,
        )
        rows = (payload or {}).get("data") or []
        items = [rec for row in rows if isinstance(row, dict) and (rec := _s2_to_raw(row.get("citedPaper") or {}))]
        return seed, items
    payload = await _s2_get(
        f"{_S2_BASE}/recommendations/v1/papers/forpaper/{s2_id}",
        params={"fields": _S2_GRAPH_FIELDS, "limit": capped},
        api_key=api_key,
        timeout=timeout,
    )
    rows = (payload or {}).get("recommendedPapers") or []
    items = [rec for row in rows if (rec := _s2_to_raw(row))]
    return seed, items


async def get_semantic_scholar_recommendations(
    positive_paper_ids: list[str],
    *,
    negative_paper_ids: list[str] | None = None,
    api_key: str = "",
    limit: int = 15,
    timeout: float = 12.0,
) -> list[dict[str, Any]]:
    pos_ids = list(
        dict.fromkeys(str(pid).strip() for pid in positive_paper_ids if str(pid).strip())
    )[:5]
    if not pos_ids:
        return []
    neg_ids = list(
        dict.fromkeys(str(pid).strip() for pid in (negative_paper_ids or []) if str(pid).strip())
    )[:5]
    capped = max(1, min(int(limit), 50))
    payload = await _s2_post(
        f"{_S2_BASE}/recommendations/v1/papers/",
        params={"fields": _S2_GRAPH_FIELDS, "limit": capped},
        json_body={"positivePaperIds": pos_ids, "negativePaperIds": neg_ids},
        api_key=api_key,
        timeout=timeout,
    )
    rows = (payload or {}).get("recommendedPapers") or []
    return [rec for row in rows if (rec := _s2_to_raw(row))]


# ---------- OpenAlex ----------
def reconstruct_openalex_abstract(inverted_index: dict[str, Any] | None) -> str:
    if not isinstance(inverted_index, dict) or not inverted_index:
        return ""
    words_by_pos: dict[int, str] = {}
    for word, positions in inverted_index.items():
        if not isinstance(word, str) or not isinstance(positions, list):
            continue
        for pos in positions:
            if isinstance(pos, int) and not isinstance(pos, bool) and pos >= 0:
                words_by_pos[pos] = word
    if not words_by_pos:
        return ""
    ordered = [words_by_pos[idx] for idx in sorted(words_by_pos)]
    return fix_mojibake(re.sub(r"\s+", " ", " ".join(ordered)).strip())


def _extract_openalex_arxiv(work: dict[str, Any]) -> str:
    ids = work.get("ids") if isinstance(work.get("ids"), dict) else {}
    if raw_arxiv := ids.get("arxiv"):
        if norm := normalize_arxiv_id(raw_arxiv):
            return norm
    for loc in work.get("locations") or []:
        if not isinstance(loc, dict):
            continue
        for field in ("landing_page_url", "pdf_url"):
            val = str(loc.get(field) or "")
            if "arxiv.org" in val.lower():
                if norm := normalize_arxiv_id(val):
                    return norm
    return ""


def _openalex_to_raw(work: dict[str, Any]) -> dict[str, Any] | None:
    if not isinstance(work, dict):
        return None
    title = fix_mojibake(re.sub(r"\s+", " ", str(work.get("title") or "")).strip())
    if not title:
        return None
    doi = normalize_doi(work.get("doi"))
    arxiv_id = _extract_openalex_arxiv(work)
    oa_id = _short_openalex_id(work.get("id"))
    primary = work.get("primary_location") if isinstance(work.get("primary_location"), dict) else {}
    best_oa = work.get("best_oa_location") if isinstance(work.get("best_oa_location"), dict) else {}
    source = primary.get("source") if isinstance(primary.get("source"), dict) else {}
    oa_info = work.get("open_access") if isinstance(work.get("open_access"), dict) else {}

    pdf_candidates: list[str] = []
    if best_oa.get("pdf_url"):
        pdf_candidates.append(str(best_oa["pdf_url"]))
    if primary.get("pdf_url"):
        pdf_candidates.append(str(primary["pdf_url"]))
    for loc in work.get("locations") or []:
        if isinstance(loc, dict) and loc.get("is_oa") and loc.get("pdf_url"):
            pdf_candidates.append(str(loc["pdf_url"]))
    pdf_urls = _dedupe_urls(pdf_candidates)

    authors: list[str] = []
    for authorship in work.get("authorships") or []:
        if not isinstance(authorship, dict):
            continue
        author = authorship.get("author") if isinstance(authorship.get("author"), dict) else {}
        name = fix_mojibake(str(author.get("display_name") or "").strip())
        if name:
            authors.append(name)

    url = (
        (f"https://doi.org/{doi}" if doi else "")
        or _http_url(best_oa.get("landing_page_url"))
        or _http_url(primary.get("landing_page_url"))
        or (f"https://openalex.org/{oa_id}" if oa_id else "")
    )
    return {
        "title": title,
        "authors": authors,
        "year": work.get("publication_year"),
        "venue": fix_mojibake(str(source.get("display_name") or "").strip()),
        "doi": doi,
        "arxiv_id": arxiv_id,
        "s2_paper_id": "",
        "openalex_id": oa_id,
        "abstract": reconstruct_openalex_abstract(work.get("abstract_inverted_index")),
        "tldr": "",
        "citation_count": int(work.get("cited_by_count") or 0),
        "url": url,
        "open_access": bool(oa_info.get("is_oa") or pdf_urls),
        "pdf_urls": pdf_urls,
        "sources": ["openalex"],
        "_pdf_origin": "openalex",
    }


def _openalex_auth_params(api_key: str = "", mailto: str = "") -> dict[str, str]:
    params: dict[str, str] = {}
    if api_key.strip():
        params["api_key"] = api_key.strip()
    if mailto.strip():
        params["mailto"] = mailto.strip()
    return params


async def _oa_get(
    url: str,
    *,
    params: dict[str, Any],
    timeout: float = 10.0,
) -> dict[str, Any] | None:
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(url, params=params)
    except httpx.TimeoutException as exc:
        raise SourceError("timeout", f"OpenAlex timed out ({type(exc).__name__})") from exc
    except httpx.HTTPError as exc:
        raise SourceError("error", f"OpenAlex request failed ({type(exc).__name__})") from exc
    if resp.status_code == 404:
        return None
    if resp.status_code == 429:
        used_up = "budget" in resp.text.lower() and not params.get("api_key")
        raise SourceError(
            "rate_limited",
            "The free daily quota without a key is used up. Add a free OpenAlex key in Settings."
            if used_up
            else "OpenAlex HTTP 429",
        )
    if resp.status_code != 200:
        raise SourceError("error", f"OpenAlex HTTP {resp.status_code}")
    try:
        data = resp.json()
    except ValueError as exc:
        raise SourceError("error", "OpenAlex returned invalid JSON") from exc
    return data if isinstance(data, dict) else None


async def search_openalex(
    query: str,
    *,
    api_key: str = "",
    mailto: str = "",
    year_from: int | None = None,
    year_to: int | None = None,
    open_access_only: bool = False,
    sort: str = "relevance",
    limit: int = 20,
    timeout: float = 10.0,
    semantic: bool = False,
) -> list[dict[str, Any]]:
    """``semantic`` matches by meaning instead of by words. It costs more of the daily quota."""
    cleaned = query.strip()
    if not cleaned:
        return []
    sort_map = {
        "citations": "cited_by_count:desc",
        "recent": "publication_date:desc",
        "relevance": "relevance_score:desc",
    }
    filters: list[str] = []
    if year_from is not None or year_to is not None:
        filters.append(f"publication_year:{year_from or 1900}-{year_to or 2100}")
    if open_access_only:
        filters.append("is_oa:true")
    params: dict[str, Any] = {
        "search.semantic" if semantic else "search": cleaned,
        "per-page": max(1, min(int(limit), 50)),
        "select": _OA_SEARCH_SELECT,
        **_openalex_auth_params(api_key, mailto),
    }
    if not semantic:  # semantic search only orders by relevance
        params["sort"] = sort_map.get(sort, "relevance_score:desc")
    if filters:
        params["filter"] = ",".join(filters)
    payload = await _oa_get(f"{_OA_BASE}/works", params=params, timeout=timeout)
    rows = (payload or {}).get("results") or []
    return [rec for row in rows if (rec := _openalex_to_raw(row))]


async def _get_openalex_work_raw(
    identifier: str,
    *,
    api_key: str = "",
    mailto: str = "",
    timeout: float = 10.0,
) -> dict[str, Any] | None:
    ident = identifier.strip()
    if not ident:
        return None
    auth = _openalex_auth_params(api_key, mailto)
    if re.match(r"^W\d+$", ident, re.IGNORECASE):
        return await _oa_get(
            f"{_OA_BASE}/works/{ident.upper()}",
            params={"select": _OA_WORK_SELECT, **auth},
            timeout=timeout,
        )
    if doi := normalize_doi(ident):
        return await _oa_get(
            f"{_OA_BASE}/works/https://doi.org/{doi}",
            params={"select": _OA_WORK_SELECT, **auth},
            timeout=timeout,
        )
    if arxiv_id := normalize_arxiv_id(ident):
        work = await _oa_get(
            f"{_OA_BASE}/works/https://doi.org/10.48550/arXiv.{arxiv_id}",
            params={"select": _OA_WORK_SELECT, **auth},
            timeout=timeout,
        )
        if work:
            return work
    payload = await _oa_get(
        f"{_OA_BASE}/works",
        params={"search": ident, "per-page": 1, "select": _OA_WORK_SELECT, **auth},
        timeout=timeout,
    )
    results = (payload or {}).get("results") or []
    return results[0] if results and isinstance(results[0], dict) else None


async def get_openalex_work(
    identifier: str,
    *,
    api_key: str = "",
    mailto: str = "",
    timeout: float = 10.0,
) -> dict[str, Any] | None:
    work = await _get_openalex_work_raw(identifier, api_key=api_key, mailto=mailto, timeout=timeout)
    return _openalex_to_raw(work) if work else None


async def get_openalex_graph(
    paper_ref: str,
    relation: Literal["citations", "references", "related"],
    *,
    title: str = "",
    api_key: str = "",
    mailto: str = "",
    limit: int = 20,
    timeout: float = 10.0,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    work = await _get_openalex_work_raw(
        paper_ref or title, api_key=api_key, mailto=mailto, timeout=timeout
    )
    if not work and title and paper_ref:
        work = await _get_openalex_work_raw(title, api_key=api_key, mailto=mailto, timeout=timeout)
    if not work:
        return None, []
    seed = _openalex_to_raw(work)
    if not seed:
        return None, []
    capped = max(1, min(int(limit), 50))
    auth = _openalex_auth_params(api_key, mailto)

    if relation == "citations":
        oa_id = seed["openalex_id"]
        if not oa_id:
            return seed, []
        # Never pass params= onto cited_by_api_url: httpx replaces its existing ?filter=cites:... query.
        payload = await _oa_get(
            f"{_OA_BASE}/works",
            params={
                "filter": f"cites:{oa_id}",
                "per-page": capped,
                "sort": "cited_by_count:desc",
                "select": _OA_SEARCH_SELECT,
                **auth,
            },
            timeout=timeout,
        )
        rows = (payload or {}).get("results") or []
        return seed, [rec for row in rows if (rec := _openalex_to_raw(row))]

    field = "referenced_works" if relation == "references" else "related_works"
    ids = [_short_openalex_id(w) for w in (work.get(field) or [])]
    ids = [wid for wid in ids if wid][:capped]
    if not ids:
        return seed, []
    payload = await _oa_get(
        f"{_OA_BASE}/works",
        params={
            "filter": f"openalex:{'|'.join(ids)}",
            "per-page": capped,
            "select": _OA_SEARCH_SELECT,
            **auth,
        },
        timeout=timeout,
    )
    rows = (payload or {}).get("results") or []
    return seed, [rec for row in rows if (rec := _openalex_to_raw(row))]


# ---------- arXiv ----------
def _parse_arxiv_atom(xml_text: str) -> list[dict[str, Any]]:
    if not xml_text or "<!DOCTYPE" in xml_text.upper() or "<!ENTITY" in xml_text.upper():
        return []
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as exc:
        raise SourceError("error", "arXiv returned malformed XML") from exc
    out: list[dict[str, Any]] = []
    for entry in root.findall("atom:entry", _ARXIV_NS):
        title = re.sub(r"\s+", " ", (entry.findtext("atom:title", "", _ARXIV_NS) or "")).strip()
        if not title or title.lower() == "error":
            continue
        raw_id = (entry.findtext("atom:id", "", _ARXIV_NS) or "").strip()
        arxiv_id = normalize_arxiv_id(raw_id)
        summary = re.sub(r"\s+", " ", (entry.findtext("atom:summary", "", _ARXIV_NS) or "")).strip()
        published = (entry.findtext("atom:published", "", _ARXIV_NS) or "").strip()
        year = int(published[:4]) if len(published) >= 4 and published[:4].isdigit() else None
        authors = [
            re.sub(r"\s+", " ", (a.findtext("atom:name", "", _ARXIV_NS) or "")).strip()
            for a in entry.findall("atom:author", _ARXIV_NS)
        ]
        authors = [a for a in authors if a]
        doi = normalize_doi(entry.findtext("arxiv:doi", "", _ARXIV_NS))
        url = _http_url(raw_id) or (f"https://arxiv.org/abs/{arxiv_id}" if arxiv_id else "")
        pdf_urls = [f"https://arxiv.org/pdf/{arxiv_id}.pdf"] if arxiv_id else []
        out.append(
            {
                "title": fix_mojibake(title),
                "authors": [fix_mojibake(a) for a in authors],
                "year": year,
                "venue": "arXiv",
                "doi": doi,
                "arxiv_id": arxiv_id,
                "s2_paper_id": "",
                "openalex_id": "",
                "abstract": fix_mojibake(summary),
                "tldr": "",
                "citation_count": 0,
                "url": url,
                "open_access": True,
                "pdf_urls": pdf_urls,
                "sources": ["arxiv"],
                "_pdf_origin": "arxiv",
            }
        )
    return out


def arxiv_search_expression(query: str, *, every_word: bool = True) -> str:
    """Folia's plain query in arXiv's syntax: quoted phrases stay together, other words are required."""
    if re.search(r"\b(?:all|ti|abs|au|cat):", query):
        return query
    phrases = [p.strip() for p in re.findall(r'"([^"]+)"', query) if p.strip()]
    rest = re.sub(r'"[^"]*"', " ", query)
    words = [w for w in re.findall(r"[^\W_]+(?:[.'][^\W_]+)*", rest) if w.lower() not in _ARXIV_STOPWORDS]
    terms = [f'all:"{p}"' for p in phrases] + [f"all:{w}" for w in dict.fromkeys(words)]
    return (" AND " if every_word else " OR ").join(terms[:10]) or f"all:{query}"


async def _arxiv_get(params: dict[str, Any], timeout: float) -> list[dict[str, Any]]:
    global _arxiv_last_request_at
    for attempt in range(2):
        async with _arxiv_lock:
            wait = _ARXIV_MIN_INTERVAL - (time.monotonic() - _arxiv_last_request_at)
            if _arxiv_last_request_at > 0.0 and wait > 0:
                await asyncio.sleep(wait)
            _arxiv_last_request_at = time.monotonic()
        try:
            async with httpx.AsyncClient(timeout=timeout, follow_redirects=True) as client:
                resp = await client.get(_ARXIV_API_URL, params=params)
        except httpx.TimeoutException as exc:
            raise SourceError("timeout", f"arXiv timed out ({type(exc).__name__})") from exc
        except httpx.HTTPError as exc:
            raise SourceError("error", f"arXiv request failed ({type(exc).__name__})") from exc
        if resp.status_code in (429, 503) and attempt == 0:
            await asyncio.sleep(min(_parse_retry_after(resp.headers.get("retry-after"), 1), 6.0))
            continue
        if resp.status_code in (429, 503):
            raise SourceError("rate_limited", f"arXiv HTTP {resp.status_code}")
        if resp.status_code != 200:
            raise SourceError("error", f"arXiv HTTP {resp.status_code}")
        return _parse_arxiv_atom(resp.text)
    return []


async def search_arxiv(
    query: str,
    *,
    year_from: int | None = None,
    year_to: int | None = None,
    sort: str = "relevance",
    limit: int = 20,
    timeout: float = 10.0,
) -> list[dict[str, Any]]:
    cleaned = query.strip()
    if not cleaned:
        return []
    params: dict[str, Any] = {
        "max_results": max(1, min(int(limit), 50)),
        "sortOrder": "descending",
    }
    if norm_id := normalize_arxiv_id(cleaned):
        items = await _arxiv_get({**params, "id_list": norm_id}, timeout)
    else:
        params["sortBy"] = "submittedDate" if sort == "recent" else "relevance"
        strict = arxiv_search_expression(cleaned)
        if year_from is not None or year_to is not None:
            dates = f"submittedDate:[{year_from or 1991}01010000 TO {year_to or 2100}12312359]"
        else:
            dates = ""

        def with_dates(expression: str) -> str:
            return f"({expression}) AND {dates}" if dates else expression

        items = await _arxiv_get({**params, "search_query": with_dates(strict)}, timeout)
        loose = arxiv_search_expression(cleaned, every_word=False)
        if not items and loose != strict and sort != "recent":
            items = await _arxiv_get({**params, "search_query": with_dates(loose)}, timeout)
    return [
        rec
        for rec in items
        if (year_from is None or (rec["year"] is not None and rec["year"] >= year_from))
        and (year_to is None or (rec["year"] is not None and rec["year"] <= year_to))
    ]


# ---------- Crossref ----------
def polite_headers(email: str = "") -> dict[str, str]:
    """Identifies the program; the contact address only when the user has set one."""
    contact = f" (mailto:{email.strip()})" if email.strip() else ""
    return {"User-Agent": f"Folia/1.0{contact}"}


async def lookup_crossref_doi(
    doi: str,
    *,
    email: str = "",
    timeout: float = 8.0,
) -> dict[str, Any] | None:
    norm = normalize_doi(doi)
    if not norm:
        return None
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(
                f"https://api.crossref.org/works/{norm}", headers=polite_headers(email)
            )
    except Exception:
        return None
    if resp.status_code != 200:
        return None
    try:
        msg = resp.json().get("message") or {}
    except ValueError:
        return None
    return crossref_to_raw(msg)


def crossref_to_raw(msg: dict[str, Any]) -> dict[str, Any] | None:
    norm = normalize_doi(msg.get("DOI"))
    titles = msg.get("title") or []
    title = fix_mojibake(str(titles[0]).strip()) if titles else ""
    if not title:
        return None
    authors = []
    for author in msg.get("author") or []:
        if isinstance(author, dict):
            full = f"{author.get('given', '')} {author.get('family', '')}".strip()
            if full:
                authors.append(fix_mojibake(full))
    year = None
    for key in ("published-print", "published-online", "issued", "created"):
        dp = (msg.get(key) or {}).get("date-parts") or []
        if dp and dp[0]:
            try:
                year = int(dp[0][0])
                break
            except (TypeError, ValueError):
                continue
    venues = msg.get("container-title") or []
    venue = fix_mojibake(str(venues[0]).strip()) if venues else ""
    abstract = fix_mojibake(re.sub(r"<[^>]+>", "", str(msg.get("abstract") or "")).strip())
    return {
        "title": title,
        "authors": authors,
        "year": year,
        "venue": venue,
        "doi": norm,
        "arxiv_id": "",
        "s2_paper_id": "",
        "openalex_id": "",
        "abstract": abstract,
        "tldr": "",
        "citation_count": int(msg.get("is-referenced-by-count") or 0),
        "url": f"https://doi.org/{norm}",
        "open_access": False,
        "pdf_urls": [],
        "sources": ["crossref"],
        "_pdf_origin": "crossref",
    }


# ---------- Unpaywall ----------
async def lookup_unpaywall_pdfs(
    doi: str,
    email: str,
    *,
    timeout: float = 8.0,
) -> list[str]:
    norm = normalize_doi(doi)
    clean_email = (email or "").strip()
    if not norm or not clean_email:
        return []
    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.get(
                f"https://api.unpaywall.org/v2/{norm}",
                params={"email": clean_email},
            )
    except Exception:
        return []
    if resp.status_code != 200:
        return []
    try:
        data = resp.json()
    except ValueError:
        return []
    if not isinstance(data, dict):
        return []
    urls: list[str] = []
    best = data.get("best_oa_location")
    if isinstance(best, dict) and best.get("url_for_pdf"):
        urls.append(str(best["url_for_pdf"]))
    for loc in data.get("oa_locations") or []:
        if isinstance(loc, dict) and loc.get("url_for_pdf"):
            urls.append(str(loc["url_for_pdf"]))
    return _dedupe_urls(urls)
