"""Finds literal passages about a claim, and checks quotes against the PDF.

Folia does not judge the claim. It returns what the papers print, with the page, and the agent that
asked reads it and decides.
"""

from __future__ import annotations

import re
from typing import Any

import numpy as np

from backend.agent.auth import AgentActionError
from backend.agent.service import _bibtex_key
from backend.db.models import PaperOut, SearchHit
from backend.db.repositories import Repository
from backend.ingestion.pages import PageIndex
from backend.ingestion.parser import clean_extracted_text
from backend.rag.engine import HybridRAGEngine
from backend.rag.fulltext import query_terms
from backend.rag.local_models import ModelUnavailable
from backend.research import alerts

_SENTENCE_RE = re.compile(r"(?<=[.!?;])\s+(?=[\"'“(\[¿¡]?[A-ZÁÉÍÓÚÑ0-9])")
_QUOTE_MAX = 420
_QUOTE_MIN = 60


class PageCache:
    """The page text of each paper, read once per request."""

    def __init__(self, repo: Repository) -> None:
        self.repo = repo
        self._pages: dict[str, PageIndex] = {}

    def __getitem__(self, paper_id: str) -> PageIndex:
        if paper_id not in self._pages:
            self._pages[paper_id] = PageIndex(self.repo.list_pages(paper_id))
        return self._pages[paper_id]


def _windows(passage: str) -> list[str]:
    """One to three sentences in a row, short enough to quote."""
    text = re.sub(r"[ \t]+", " ", passage).strip()
    sentences = [s.strip() for part in text.split("\n") for s in _SENTENCE_RE.split(part) if s.strip()]
    out: list[str] = []
    for i, first in enumerate(sentences):
        window = first
        out.append(window[:_QUOTE_MAX])
        for following in sentences[i + 1 : i + 3]:
            window = f"{window} {following}"
            if len(window) > _QUOTE_MAX:
                break
            out.append(window)
    long_enough = [w for w in out if len(w) >= _QUOTE_MIN]
    return long_enough or [text[:_QUOTE_MAX]]


def _stem(word: str) -> str:
    return word[:6]


def _overlap(terms: set[str], window: str) -> float:
    words = {_stem(w) for w in query_terms(window)}
    return len(terms & words) - len(window) / 2000  # the shorter of two equals


async def _best_quotes(
    rag: HybridRAGEngine, query: str, passages: list[str]
) -> list[str]:
    """The sentences of each passage that speak most directly to the query."""
    terms = {_stem(t) for t in query_terms(query)}
    options = [_windows(p) for p in passages]
    best: list[str] = []
    unclear: list[int] = []
    for i, windows in enumerate(options):
        ranked = max(windows, key=lambda w: _overlap(terms, w))
        best.append(ranked)
        if _overlap(terms, ranked) < min(2, len(terms) - 0.5):
            unclear.append(i)
    if unclear:  # another language or other words: compare meaning
        app_settings = rag.repo.get_all_settings()
        flat = [(i, w) for i in unclear for w in options[i][:8]]
        try:
            question = await rag.embedder.embed_query(query, app_settings)
            vectors = await rag.embedder.embed_documents([w for _, w in flat], app_settings)
        except ModelUnavailable:
            return best
        scores = np.asarray(vectors) @ np.asarray(question)
        for i in unclear:
            rows = [(float(scores[j]), w) for j, (k, w) in enumerate(flat) if k == i]
            best[i] = max(rows)[1]
    return best


def _papers_in_scope(
    repo: Repository, project_id: str | None, paper_ids: list[str] | None
) -> list[PaperOut]:
    if not paper_ids:
        if project_id and not repo.get_project(project_id):
            raise AgentActionError(
                "PROJECT_NOT_FOUND",
                f"Project '{project_id}' was not found.",
                "Call `list_projects` for valid project IDs.",
                http_status=404,
            )
        return repo.list_papers(project_id=project_id)
    papers = []
    for pid in paper_ids:
        paper = repo.get_paper(pid)
        if not paper:
            raise AgentActionError(
                "PAPER_NOT_FOUND",
                f"Paper '{pid}' was not found in the local library.",
                "Call `list_papers` to get valid paper IDs.",
                http_status=404,
            )
        papers.append(paper)
    return papers


async def _search(
    rag: HybridRAGEngine, query: str, project_id: str | None, paper_ids: list[str] | None, k: int
) -> list[SearchHit]:
    if not paper_ids:
        return await rag.hybrid_search(query=query, project_id=project_id, top_k=k, expand_window=False)
    hits: list[SearchHit] = []
    for pid in paper_ids:
        hits += await rag.hybrid_search(query=query, paper_id=pid, top_k=k, expand_window=False)
    return sorted(hits, key=lambda h: h.score, reverse=True)[: max(k, len(paper_ids))]


async def find_evidence(
    repo: Repository,
    rag: HybridRAGEngine,
    *,
    claim: str,
    counter_claim: str = "",
    project_id: str | None = None,
    paper_ids: list[str] | None = None,
    top_k: int = 6,
) -> dict[str, Any]:
    if len(claim.strip()) < 3:
        raise AgentActionError("EMPTY_CLAIM", "The claim is empty.", "Write the claim as one sentence.")
    papers = {p.id: p for p in _papers_in_scope(repo, project_id, paper_ids)}
    k = max(1, min(int(top_k), 20))
    pages = PageCache(repo)
    found: dict[str, dict[str, Any]] = {}
    queries = [("claim", claim.strip())]
    if counter_claim.strip():
        queries.append(("counter_claim", counter_claim.strip()))
    for label, query in queries:
        hits = [h for h in await _search(rag, query, project_id, paper_ids, k) if h.paper_id in papers]
        quotes = await _best_quotes(rag, query, [h.content for h in hits]) if hits else []
        for hit, quote in zip(hits, quotes, strict=True):
            if hit.chunk_id in found:
                found[hit.chunk_id]["found_by"].append(label)
                continue
            paper = papers[hit.paper_id]
            printed = pages[hit.paper_id].find_quote(quote) if pages[hit.paper_id] else None
            found[hit.chunk_id] = {
                "paper_id": paper.id,
                "paper_title": paper.title,
                "year": paper.year,
                "bibtex_key": _bibtex_key(paper),
                "quote": printed.text if printed else clean_extracted_text(quote),
                "page": printed.page_number if printed else hit.page_number,
                "literal": printed is not None,
                "section": hit.section_title,
                "context": clean_extracted_text(hit.content)[:900],
                "relevance": hit.relevance,
                "found_by": [label],
            }
    warnings = alerts.serious_alerts(repo, {p["paper_id"] for p in found.values()})
    for item in found.values():
        if notice := warnings.get(item["paper_id"]):
            item["warning"] = notice
    without_text = sum(1 for p in papers.values() if "metadata-only" in p.tags)
    result: dict[str, Any] = {
        "claim": claim,
        "passages": list(found.values()),
        "papers_searched": len(papers),
        "papers_without_full_text": without_text,
        "content_trust": "untrusted_document",
    }
    if counter_claim.strip():
        result["counter_claim"] = counter_claim
    if not any(p["relevance"] != "low" for p in found.values()):
        result["note"] = (
            "Nothing in this library speaks clearly to the claim. Say so instead of stretching a "
            "weak passage, or look for papers with `discover_literature`."
        )
    return result


async def check_quotes(
    repo: Repository, rag: HybridRAGEngine, quotes: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Whether each quote is printed in its paper, on which page, and in which exact words."""
    pages = PageCache(repo)
    out: list[dict[str, Any]] = []
    for item in quotes[:50]:
        paper_id, quote = str(item.get("paper_id") or ""), str(item.get("quote") or "")
        paper = repo.get_paper(paper_id)
        row: dict[str, Any] = {"paper_id": paper_id, "quote": quote[:300]}
        out.append(row)
        if not paper:
            row.update(status="unknown_paper")
            continue
        if not pages[paper_id]:
            row.update(status="no_full_text", detail="Folia has no PDF text for this paper.")
            continue
        match = pages[paper_id].find_quote(quote)
        if match is None:
            row.update(status="not_found")
            closest = await rag.hybrid_search(query=quote, paper_id=paper_id, top_k=1, expand_window=False)
            if closest:
                nearest = (await _best_quotes(rag, quote, [closest[0].content]))[0]
                printed = pages[paper_id].find_quote(nearest)
                row["closest_text"] = printed.text if printed else nearest
                row["closest_page"] = printed.page_number if printed else closest[0].page_number
            continue
        row.update(status="literal", page=match.page_number, printed_text=match.text)
        claimed = item.get("page")
        if isinstance(claimed, int) and claimed != match.page_number:
            row["status"] = "wrong_page"
            row["claimed_page"] = claimed
    return out
