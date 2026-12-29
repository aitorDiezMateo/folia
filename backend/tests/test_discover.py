"""Comprehensive offline tests for Discover (AI-Assisted Academic Paper Search)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.api import routes
from backend.db.database import Database, set_db
from backend.db.repositories import Repository
from backend.discover import clients, service
from backend.discover.merger import (
    annotate_library_matches,
    compute_pdf_status,
    merge_candidates,
    normalize_arxiv_id,
    normalize_doi,
)
from backend.llm.generators import (
    plan_discover_queries,
    rerank_discover_candidates,
    synthesize_discover_results,
)
from backend.llm.providers import LLMRouter
from backend.main import create_app


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    instance = Database(tmp_path / "discover_test.db", embedding_dim=384)
    set_db(instance)
    return instance


@pytest.fixture()
def client(db: Database) -> TestClient:
    with TestClient(create_app()) as c:
        yield c


def _repo() -> Repository:
    return Repository(routes.get_db())


def _enable_anthropic(client: TestClient) -> None:
    resp = client.patch(
        "/api/settings",
        json={
            "providers": {
                "anthropic": {
                    "enabled": True,
                    "api_key": "sk-test-discover-9999",
                    "default_model": "claude-sonnet-5-6",
                }
            }
        },
    )
    assert resp.status_code == 200


def _anthropic_message(text: str) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "model": "claude-sonnet-5-6",
            "content": [{"type": "text", "text": text}],
            "usage": {"input_tokens": 120, "output_tokens": 60},
        },
    )


def _mock_async_client(
    monkeypatch: pytest.MonkeyPatch, module: Any, handler: Any
) -> None:
    transport = httpx.MockTransport(handler)
    real_async_client = httpx.AsyncClient

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs.setdefault("transport", transport)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(module.httpx, "AsyncClient", factory)


def _make_pdf_bytes(title: str = "Sample Paper", body: str = "Hybrid forecasting results improve RMSE by 15%.") -> bytes:
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((54, 72), title, fontsize=14, fontname="hebo")
    page.insert_text((54, 108), "Ada Lovelace, Alan Turing", fontsize=10, fontname="helv")
    page.insert_text((54, 144), "Abstract", fontsize=11, fontname="hebo")
    page.insert_text((54, 168), body, fontsize=10, fontname="helv")
    page.insert_text((54, 210), "1. Introduction", fontsize=11, fontname="hebo")
    page.insert_text((54, 232), "Short-term load forecasting reduces peak energy demand.", fontsize=10, fontname="helv")
    raw = doc.tobytes()
    doc.close()
    return raw


# ---------- OpenAlex ----------
def test_openalex_abstract_reconstruction_and_pdf_extraction(monkeypatch: pytest.MonkeyPatch) -> None:
    inverted = {
        "buildings.": [4],
        "Load": [0],
        "forecasting": [1],
        "commercial": [3],
        "for": [2],
    }
    assert (
        clients.reconstruct_openalex_abstract(inverted)
        == "Load forecasting for commercial buildings."
    )
    assert clients.reconstruct_openalex_abstract(None) == ""
    assert clients.reconstruct_openalex_abstract({"bad": ["x", True, -1]}) == ""

    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "id": "https://openalex.org/W1234567890",
                        "doi": "https://doi.org/10.1016/j.apenergy.2025.001",
                        "title": "Hybrid Load Forecasting in Buildings",
                        "authorships": [
                            {"author": {"display_name": "Ada Lovelace"}},
                            {"author": {"display_name": "Grace Hopper"}},
                        ],
                        "publication_year": 2025,
                        "primary_location": {
                            "source": {"display_name": "Applied Energy"},
                            "pdf_url": "https://example.edu/primary.pdf",
                            "landing_page_url": "https://example.edu/landing",
                        },
                        "best_oa_location": {
                            "pdf_url": "https://example.edu/best.pdf",
                            "landing_page_url": "https://example.edu/best",
                        },
                        "locations": [
                            {
                                "is_oa": True,
                                "pdf_url": "https://arxiv.org/pdf/2501.01234v2.pdf",
                                "landing_page_url": "https://arxiv.org/abs/2501.01234v2",
                            },
                            {
                                "is_oa": True,
                                "pdf_url": "https://example.edu/best.pdf",
                            },
                            {
                                "is_oa": False,
                                "pdf_url": "https://paywall.example/secret.pdf",
                            },
                        ],
                        "open_access": {"is_oa": True},
                        "cited_by_count": 42,
                        "abstract_inverted_index": inverted,
                        "ids": {"arxiv": "https://arxiv.org/abs/2501.01234v2"},
                    }
                ]
            },
        )

    _mock_async_client(monkeypatch, clients, handler)
    results = asyncio.run(
        clients.search_openalex(
            "load forecasting",
            api_key="oa-key",
            mailto="researcher@example.edu",
            year_from=2022,
            year_to=2025,
            open_access_only=True,
            sort="citations",
            limit=10,
        )
    )
    assert len(results) == 1
    item = results[0]
    assert item["openalex_id"] == "W1234567890"
    assert item["doi"] == "10.1016/j.apenergy.2025.001"
    assert item["arxiv_id"] == "2501.01234"
    assert item["venue"] == "Applied Energy"
    assert item["abstract"] == "Load forecasting for commercial buildings."
    assert item["citation_count"] == 42
    assert item["open_access"] is True
    assert item["pdf_urls"] == [
        "https://example.edu/best.pdf",
        "https://example.edu/primary.pdf",
        "https://arxiv.org/pdf/2501.01234v2.pdf",
    ]
    req = captured[0]
    assert req.url.params["api_key"] == "oa-key"
    assert req.url.params["mailto"] == "researcher@example.edu"
    assert req.url.params["sort"] == "cited_by_count:desc"
    assert "publication_year:2022-2025" in req.url.params["filter"]
    assert "is_oa:true" in req.url.params["filter"]


# ---------- Semantic Scholar Rate Limiter & Backoff ----------
def test_semantic_scholar_rate_limiter_and_429_backoff(monkeypatch: pytest.MonkeyPatch) -> None:
    clients._s2_last_request_at = 0.0
    fake_clock = 100.0
    sleeps: list[float] = []
    calls: list[tuple[float, str]] = []

    def fake_monotonic() -> float:
        return fake_clock

    async def fake_sleep(delay: float) -> None:
        nonlocal fake_clock
        sleeps.append(delay)
        fake_clock += delay

    monkeypatch.setattr(clients.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(clients.asyncio, "sleep", fake_sleep)

    attempt_count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempt_count
        calls.append((fake_clock, request.headers.get("x-api-key", "")))
        attempt_count += 1
        if attempt_count == 1:
            return httpx.Response(429, headers={"Retry-After": "99"})
        return httpx.Response(
            200,
            json={
                "data": [
                    {
                        "paperId": "s2abc",
                        "title": "Transformer Forecasting",
                        "authors": [{"name": "Ada Lovelace"}],
                        "year": 2024,
                        "venue": "NeurIPS",
                        "externalIds": {"DOI": "10.1000/test"},
                        "abstract": "Short abstract.",
                        "tldr": {"text": "Transformers help forecasting."},
                        "url": "https://www.semanticscholar.org/paper/s2abc",
                        "citationCount": 12,
                        "openAccessPdf": {"url": "https://pdfs.semanticscholar.org/test.pdf"},
                    }
                ]
            },
        )

    _mock_async_client(monkeypatch, clients, handler)

    async def run_two() -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        return await asyncio.gather(
            clients.search_semantic_scholar("query one", api_key="s2-secret"),
            clients.search_semantic_scholar("query two", api_key="s2-secret"),
        )

    first, second = asyncio.run(run_two())
    assert len(first) == 1 and len(second) == 1
    assert len(calls) == 3  # 429 + retry + second query
    assert all(key == "s2-secret" for _, key in calls)
    # Retry-After capped at 6.0s
    assert 6.0 in sleeps
    # Consecutive calls spaced by >= 1.05s
    assert calls[1][0] - calls[0][0] >= 1.05 - 1e-6
    assert calls[2][0] - calls[1][0] >= 1.05 - 1e-6


# ---------- arXiv ----------
def test_arxiv_atom_parsing_and_year_filter(monkeypatch: pytest.MonkeyPatch) -> None:
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
      <entry>
        <id>http://arxiv.org/abs/2501.01234v3</id>
        <published>2025-01-10T00:00:00Z</published>
        <title>Neural  Load Forecasting</title>
        <summary>A neural forecasting architecture.</summary>
        <author><name>Ada Lovelace</name></author>
        <arxiv:doi>10.1016/j.apenergy.2025.999</arxiv:doi>
      </entry>
      <entry>
        <id>http://arxiv.org/abs/1901.00001v1</id>
        <published>2019-01-01T00:00:00Z</published>
        <title>Old Paper</title>
        <summary>Older work.</summary>
        <author><name>Old Author</name></author>
      </entry>
    </feed>"""
    _mock_async_client(
        monkeypatch, clients, lambda req: httpx.Response(200, text=xml)
    )
    items = asyncio.run(clients.search_arxiv("load forecasting", year_from=2022))
    assert len(items) == 1
    assert items[0]["arxiv_id"] == "2501.01234"
    assert items[0]["doi"] == "10.1016/j.apenergy.2025.999"
    assert items[0]["title"] == "Neural Load Forecasting"
    assert items[0]["pdf_urls"] == ["https://arxiv.org/pdf/2501.01234.pdf"]
    assert items[0]["open_access"] is True


# ---------- Merger & pdf_status ----------
def test_merge_candidates_dedup_and_pdf_status() -> None:
    assert normalize_doi("https://doi.org/10.1016/J.Test.1.") == "10.1016/j.test.1"
    assert normalize_arxiv_id("arXiv:2501.01234v3") == "2501.01234"
    assert compute_pdf_status(["https://a.pdf"], False, "") == "direct"
    assert compute_pdf_status([], True, "10.1000/abc") == "unpaywall_possible"
    assert compute_pdf_status([], False, "10.1000/abc") == "paywall"
    assert compute_pdf_status([], True, "") == "paywall"

    raw = [
        {
            "title": "Short-Term Load Forecasting in Commercial Buildings",
            "authors": ["Ada Lovelace"],
            "year": 2024,
            "venue": "arXiv",
            "doi": "",
            "arxiv_id": "2401.05555v2",
            "abstract": "Short abstract.",
            "tldr": "",
            "citation_count": 3,
            "open_access": True,
            "pdf_urls": ["https://arxiv.org/pdf/2401.05555.pdf"],
            "sources": ["arxiv"],
            "_pdf_origin": "arxiv",
        },
        {
            "title": "Short-Term Load Forecasting in Commercial Buildings",
            "authors": ["Ada Lovelace", "Grace Hopper"],
            "year": 2025,
            "venue": "Applied Energy",
            "doi": "10.1016/j.apenergy.2025.123",
            "arxiv_id": "2401.05555",
            "s2_paper_id": "s2-123",
            "abstract": "This is a substantially longer abstract returned by Semantic Scholar.",
            "tldr": "Hybrid model beats baselines.",
            "citation_count": 19,
            "open_access": True,
            "pdf_urls": ["https://pdfs.semanticscholar.org/paper.pdf"],
            "sources": ["semantic_scholar"],
            "_pdf_origin": "semantic_scholar",
        },
        {
            "title": "Short-Term Load Forecasting in Commercial Buildings!",
            "authors": ["Ada Lovelace", "Grace Hopper"],
            "year": 2025,
            "venue": "Applied Energy",
            "doi": "",
            "arxiv_id": "",
            "openalex_id": "W999",
            "abstract": "Medium abstract.",
            "citation_count": 25,
            "open_access": True,
            "pdf_urls": ["https://repo.example.org/oa.pdf"],
            "sources": ["openalex"],
            "_pdf_origin": "openalex",
        },
        {
            "title": "Closed Access Paper",
            "authors": ["Alan Turing"],
            "year": 2023,
            "doi": "10.1000/closed",
            "open_access": False,
            "pdf_urls": [],
            "sources": ["openalex"],
        },
        {
            "title": "Open Access Without Direct PDF",
            "authors": ["Alan Turing"],
            "year": 2023,
            "doi": "10.1000/oa-no-pdf",
            "open_access": True,
            "pdf_urls": [],
            "sources": ["openalex"],
        },
    ]
    merged = merge_candidates(raw)
    assert len(merged) == 3

    first = merged[0]
    assert first["candidate_id"] == "doi:10.1016/j.apenergy.2025.123"
    assert first["sources"] == ["openalex", "semantic_scholar", "arxiv"]
    assert first["citation_count"] == 25
    assert first["venue"] == "Applied Energy"
    assert first["tldr"] == "Hybrid model beats baselines."
    assert "substantially longer" in first["abstract"]
    assert first["pdf_urls"] == [
        "https://arxiv.org/pdf/2401.05555.pdf",
        "https://pdfs.semanticscholar.org/paper.pdf",
        "https://repo.example.org/oa.pdf",
    ]
    assert first["pdf_status"] == "direct"
    assert merged[1]["pdf_status"] == "paywall"
    assert merged[2]["pdf_status"] == "unpaywall_possible"


# ---------- SQLite Cache & Live Library Annotation ----------
def test_discover_cache_ttl_expiration_and_live_in_library(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo()
    repo.set_discover_cache("k:fresh", "search", {"ok": True}, ttl_seconds=60)
    assert repo.get_discover_cache("k:fresh") == {"ok": True}

    repo.set_discover_cache("k:stale", "search", {"ok": False}, ttl_seconds=60)
    with repo.db.connection() as conn:
        conn.execute(
            "UPDATE discover_cache SET expires_at = datetime('now', '-5 seconds') WHERE cache_key = 'k:stale'"
        )
    assert repo.get_discover_cache("k:stale") is None
    with repo.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM discover_cache WHERE cache_key = 'k:stale'").fetchone()[0] == 0
    assert repo.clear_discover_cache() == 1

    project_id = client.get("/api/projects").json()[0]["id"]
    oa_calls = 0

    async def fake_oa(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        nonlocal oa_calls
        oa_calls += 1
        return [
            {
                "title": "Caching Test Paper",
                "authors": ["Ada Lovelace"],
                "year": 2025,
                "doi": "10.1016/j.cache.2025.01",
                "open_access": True,
                "pdf_urls": ["https://example.org/paper.pdf"],
                "sources": ["openalex"],
            }
        ]

    monkeypatch.setattr(service, "search_openalex", fake_oa)
    req = {
        "query": "caching test paper",
        "mode": "direct",
        "project_id": project_id,
        "sources": ["openalex"],
    }
    first = client.post("/api/discover/search", json=req).json()
    assert first["cached"] is False
    assert first["source_status"]["openalex"]["status"] == "ok"
    assert first["source_status"]["semantic_scholar"]["status"] == "skipped"
    assert first["source_status"]["arxiv"]["status"] == "skipped"
    assert first["candidates"][0]["in_library"] is False
    assert oa_calls == 1

    # Add matching paper to DB after caching; cache hit must reflect live in_library=True
    created = repo.create_paper(
        project_id=project_id,
        title="Caching Test Paper",
        authors=["Ada Lovelace"],
        year=2025,
        doi="10.1016/j.cache.2025.01",
        arxiv_id="",
        venue="",
        abstract="",
        csl_json={},
        file_path="missing.pdf",
        short_summary="",
        page_count=1,
        parsed_markdown="",
    )
    second = client.post("/api/discover/search", json=req).json()
    assert second["cached"] is True
    assert oa_calls == 1
    assert second["candidates"][0]["in_library"] is True
    assert second["candidates"][0]["library_paper_id"] == created.id

    # force_refresh bypasses cache
    third = client.post("/api/discover/search", json={**req, "force_refresh": True}).json()
    assert third["cached"] is False
    assert oa_calls == 2

    # Ensure annotate_library_matches also matches fuzzy title >= 0.92
    annotated = annotate_library_matches(
        [{"title": "Caching Test Paper!", "doi": "", "arxiv_id": ""}], [created]
    )
    assert annotated[0]["in_library"] is True


# ---------- AI Generators & Usage Tracking ----------
def test_discover_ai_generators_and_usage(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo()
    offline_router = LLMRouter(repo.get_all_settings())

    # Offline fallbacks
    plan_off = asyncio.run(plan_discover_queries(offline_router, "load forecasting buildings", "es"))
    assert plan_off["queries"] == ["load forecasting buildings"]
    assert plan_off["generated_by"] == "local-extractor"

    sample_cands = [
        {
            "candidate_id": "doi:10.1000/a",
            "title": "Hybrid Forecasting Model",
            "authors": ["Ada Lovelace"],
            "year": 2024,
            "venue": "Applied Energy",
            "abstract": "Combines LSTM and XGBoost for short-term building demand forecasting.",
            "citation_count": 30,
        },
        {
            "candidate_id": "doi:10.1000/b",
            "title": "Classical ARIMA Baseline",
            "authors": ["Alan Turing"],
            "year": 2019,
            "venue": "Energy",
            "abstract": "Evaluates seasonal ARIMA on commercial meter traces.",
            "citation_count": 90,
        },
    ]
    reranked_off, reranked_by_off = asyncio.run(
        rerank_discover_candidates(offline_router, "hybrid forecasting", sample_cands, "en")
    )
    assert reranked_off == sample_cands
    assert reranked_by_off == ""

    synth_off = asyncio.run(
        synthesize_discover_results(offline_router, "hybrid forecasting", sample_cands, "es")
    )
    assert synth_off["generated_by"] == "local-extractor"
    assert "Hybrid Forecasting Model" in synth_off["markdown"]

    # Online mocked LLM calls + llm_usage recording
    _enable_anthropic(client)
    call_idx = 0

    def llm_handler(request: httpx.Request) -> httpx.Response:
        nonlocal call_idx
        call_idx += 1
        body = request.content.decode("utf-8")
        if "search planner" in body:
            return _anthropic_message(
                json.dumps(
                    {
                        "queries": [
                            "short-term load forecasting commercial buildings",
                            "hybrid machine learning building demand",
                        ],
                        "year_from": 2022,
                        "year_to": None,
                        "open_access_only": True,
                        "intent_summary": "Busca modelos híbridos recientes en acceso abierto.",
                    }
                )
            )
        if "relevance reranker" in body:
            return _anthropic_message(
                json.dumps(
                    {
                        "rankings": [
                            {"index": 0, "relevance_score": 0.94, "why_relevant": "Encaja directamente."},
                            {"index": 1, "relevance_score": 0.42, "why_relevant": "Baseline clásico útil."},
                        ]
                    }
                )
            )
        return _anthropic_message("### Métodos dominantes\n- Hybrid Forecasting Model (2024)")

    import backend.llm.providers as providers_mod

    _mock_async_client(monkeypatch, providers_mod, llm_handler)

    async def fake_oa_search(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            {**sample_cands[1], "doi": "10.1000/b", "open_access": True, "pdf_urls": [], "sources": ["openalex"]},
            {**sample_cands[0], "doi": "10.1000/a", "open_access": True, "pdf_urls": [], "sources": ["openalex"]},
        ]

    monkeypatch.setattr(service, "search_openalex", fake_oa_search)

    # User explicitly sets year_from=2020; must win over planned year_from=2022,
    # while planned open_access_only=True is adopted when user left it False.
    resp = client.post(
        "/api/discover/search",
        json={
            "query": "modelos híbridos de predicción energética",
            "mode": "ai",
            "sources": ["openalex"],
            "year_from": 2020,
            "open_access_only": False,
            "rerank": True,
            "language": "es",
        },
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["plan"]["generated_by"] == "anthropic/claude-haiku-5-5"
    assert data["plan"]["year_from"] == 2020
    assert data["plan"]["open_access_only"] is True
    assert data["reranked_by"] == "anthropic/claude-haiku-5-5"
    # 2019 paper filtered out by user year_from=2020
    assert len(data["candidates"]) == 1
    assert data["candidates"][0]["title"] == "Hybrid Forecasting Model"
    assert data["candidates"][0]["relevance_score"] == 0.94

    synth_resp = client.post(
        "/api/discover/synthesize",
        json={"query": "hybrid forecasting", "candidates": sample_cands * 12, "language": "es"},
    )
    assert synth_resp.status_code == 200
    assert synth_resp.json()["generated_by"] == "anthropic/claude-sonnet-5-6"
    assert "Hybrid Forecasting Model" in synth_resp.json()["markdown"]

    ops = {row["operation"] for row in repo.get_usage_summary()["by_operation"]}
    assert {"discover_plan", "discover_rerank", "discover_synthesis"} <= ops


# ---------- Graph Endpoint ----------
def test_discover_graph_s2_primary_and_openalex_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo()
    project_id = client.get("/api/projects").json()[0]["id"]
    seed_paper = repo.create_paper(
        project_id=project_id,
        title="Seed Forecasting Paper",
        authors=["Ada Lovelace"],
        year=2022,
        doi="10.1016/j.seed.2022.01",
        arxiv_id="",
        venue="Applied Energy",
        abstract="",
        csl_json={},
        file_path="seed.pdf",
        short_summary="",
        page_count=1,
        parsed_markdown="",
    )

    async def oa_cites_ok(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return (
            {"title": "Seed Forecasting Paper", "doi": "10.1016/j.seed.2022.01", "openalex_id": "W999"},
            [
                {
                    "title": "Minor Citing Paper",
                    "authors": ["Grace Hopper"],
                    "year": 2026,
                    "doi": "10.1000/citing-minor",
                    "citation_count": 2,
                    "open_access": True,
                    "pdf_urls": [],
                    "sources": ["openalex"],
                },
                {
                    "title": "Seminal Citing Paper",
                    "authors": ["Grace Hopper"],
                    "year": 2023,
                    "doi": "10.1000/citing-seminal",
                    "citation_count": 4200,
                    "open_access": True,
                    "pdf_urls": [],
                    "sources": ["openalex"],
                },
            ],
        )

    async def s2_ok(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return (
            {"title": "Seed Forecasting Paper", "doi": "10.1016/j.seed.2022.01", "s2_paper_id": "s2seed"},
            [
                {
                    "title": "Citing Paper A",
                    "authors": ["Grace Hopper"],
                    "year": 2024,
                    "doi": "10.1000/citing-a",
                    "citation_count": 50,
                    "open_access": True,
                    "pdf_urls": [],
                    "sources": ["semantic_scholar"],
                }
            ],
        )

    # Citations use OpenAlex primary sorted by citation count desc
    monkeypatch.setattr(service, "get_openalex_graph", oa_cites_ok)
    monkeypatch.setattr(service, "get_semantic_scholar_graph", s2_ok)
    r1 = client.post(
        "/api/discover/graph",
        json={
            "library_paper_id": seed_paper.id,
            "relation": "citations",
            "project_id": project_id,
        },
    ).json()
    assert r1["source"] == "openalex"
    assert r1["cached"] is False
    assert r1["seed"]["openalex_id"] == "W999"
    assert [c["title"] for c in r1["candidates"]] == ["Seminal Citing Paper", "Minor Citing Paper"]

    # Cached hit
    r1_cached = client.post(
        "/api/discover/graph",
        json={
            "library_paper_id": seed_paper.id,
            "relation": "citations",
            "project_id": project_id,
        },
    ).json()
    assert r1_cached["cached"] is True

    # OpenAlex fails on citations -> Semantic Scholar fallback
    async def oa_fail(*args: Any, **kwargs: Any) -> tuple[Any, list[Any]]:
        raise clients.SourceError("error", "OpenAlex HTTP 500")

    monkeypatch.setattr(service, "get_openalex_graph", oa_fail)
    r1_fb = client.post(
        "/api/discover/graph",
        json={
            "library_paper_id": seed_paper.id,
            "relation": "citations",
            "project_id": project_id,
            "force_refresh": True,
        },
    ).json()
    assert r1_fb["source"] == "semantic_scholar"
    assert "OpenAlex unavailable" in r1_fb["warning"]
    assert r1_fb["candidates"][0]["title"] == "Citing Paper A"

    # References keep S2 primary and fall back to OpenAlex when S2 is rate-limited
    async def s2_fail(*args: Any, **kwargs: Any) -> tuple[Any, list[Any]]:
        raise clients.SourceError("rate_limited", "Semantic Scholar HTTP 429")

    async def oa_ok(*args: Any, **kwargs: Any) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        return (
            {"title": "Seed Forecasting Paper", "doi": "10.1016/j.seed.2022.01", "openalex_id": "W111"},
            [
                {
                    "title": "Reference Paper B",
                    "authors": ["Alan Turing"],
                    "year": 2020,
                    "doi": "10.1000/ref-b",
                    "open_access": False,
                    "pdf_urls": [],
                    "sources": ["openalex"],
                }
            ],
        )

    monkeypatch.setattr(service, "get_semantic_scholar_graph", s2_fail)
    monkeypatch.setattr(service, "get_openalex_graph", oa_ok)
    r2 = client.post(
        "/api/discover/graph",
        json={
            "paper_ref": "10.1016/j.seed.2022.01",
            "relation": "references",
            "project_id": project_id,
        },
    ).json()
    assert r2["source"] == "openalex"
    assert r2["warning"]
    assert r2["candidates"][0]["title"] == "Reference Paper B"


def test_keyword_mode_alias_and_venue_normalization(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.discover.merger import _normalize_venue

    assert _normalize_venue("neural information processing systems") == "Neural Information Processing Systems"
    assert _normalize_venue("international conference on machine learning") == "International Conference on Machine Learning"
    assert _normalize_venue("arXiv.org") == "arXiv.org"
    assert _normalize_venue("ITISE 2026") == "ITISE 2026"

    async def fake_oa(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            {
                "title": "Keyword Test Paper",
                "authors": ["Ada Lovelace"],
                "year": 2025,
                "venue": "neural information processing systems",
                "doi": "10.1000/kw-1",
                "open_access": True,
                "pdf_urls": [],
                "sources": ["openalex"],
            }
        ]

    monkeypatch.setattr(service, "search_openalex", fake_oa)
    r_kw = client.post(
        "/api/discover/search",
        json={"query": "transformer test", "mode": "keyword", "sources": ["openalex"]},
    )
    assert r_kw.status_code == 200, r_kw.text
    d_kw = r_kw.json()
    assert d_kw["mode"] == "keyword"
    assert d_kw["cached"] is False
    assert d_kw["candidates"][0]["venue"] == "Neural Information Processing Systems"

    # Shares cache key with mode="direct"
    r_dir = client.post(
        "/api/discover/search",
        json={"query": "transformer test", "mode": "direct", "sources": ["openalex"]},
    )
    assert r_dir.status_code == 200, r_dir.text
    d_dir = r_dir.json()
    assert d_dir["mode"] == "direct"
    assert d_dir["cached"] is True


# ---------- Import Discover Endpoint ----------
def test_import_discover_direct_unpaywall_paywall_and_duplicate(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    project_id = client.get("/api/projects").json()[0]["id"]
    pdf_bytes = _make_pdf_bytes()

    client.patch(
        "/api/settings",
        json={
            "academic_search": {
                "crossref_email": "researcher@example.edu",
                "unpaywall_enabled": True,
            }
        },
    )

    async def fake_download(url: str, target: Path) -> bool:
        if "good" in url or "unpaywall.example" in url or "arxiv.org/pdf" in url:
            target.write_bytes(pdf_bytes)
            return True
        return False

    monkeypatch.setattr(service, "download_pdf", fake_download)
    unpaywall_calls: list[str] = []

    async def fake_unpaywall(doi: str, email: str, *, timeout: float = 8.0) -> list[str]:
        unpaywall_calls.append(doi)
        if doi == "10.1000/unpaywall-hit":
            return ["https://unpaywall.example/found.pdf"]
        return []

    monkeypatch.setattr(service, "lookup_unpaywall_pdfs", fake_unpaywall)

    # 1. Direct arXiv PDF download + parse + index
    direct_cand = {
        "candidate_id": "arxiv:2501.01234",
        "title": "Direct arXiv Paper",
        "authors": ["Ada Lovelace"],
        "year": 2025,
        "doi": "10.1000/direct-arxiv",
        "arxiv_id": "2501.01234",
        "abstract": "Verified abstract from registry.",
        "open_access": True,
        "pdf_urls": ["https://arxiv.org/pdf/2501.01234.pdf"],
        "pdf_status": "direct",
        "sources": ["arxiv"],
    }
    res1 = client.post(
        f"/api/projects/{project_id}/papers/import-discover",
        json={"candidate": direct_cand},
    )
    assert res1.status_code == 200, res1.text
    d1 = res1.json()
    assert d1["pdf_downloaded"] is True
    assert d1["pdf_source"] == "arxiv"
    assert d1["already_existed"] is False
    assert d1["paper"]["title"] == "Direct arXiv Paper"
    assert d1["paper"]["is_indexed"] is True

    # 2. Duplicate prevention
    res_dup = client.post(
        f"/api/projects/{project_id}/papers/import-discover",
        json={"candidate": direct_cand},
    ).json()
    assert res_dup["already_existed"] is True
    assert res_dup["pdf_downloaded"] is True
    assert res_dup["pdf_source"] == "none"
    assert res_dup["paper"]["id"] == d1["paper"]["id"]

    # 3. Unpaywall fallback
    unpaywall_cand = {
        "candidate_id": "doi:10.1000/unpaywall-hit",
        "title": "Unpaywall Resolved Paper",
        "authors": ["Grace Hopper"],
        "year": 2024,
        "doi": "10.1000/unpaywall-hit",
        "abstract": "Resolved via Unpaywall.",
        "open_access": True,
        "pdf_urls": [],
        "pdf_status": "unpaywall_possible",
        "sources": ["openalex"],
    }
    d2 = client.post(
        f"/api/projects/{project_id}/papers/import-discover",
        json={"candidate": unpaywall_cand},
    ).json()
    assert d2["pdf_downloaded"] is True
    assert d2["pdf_source"] == "unpaywall"
    assert d2["already_existed"] is False
    assert unpaywall_calls == ["10.1000/unpaywall-hit"]

    # 4. Paywall fallback (metadata-only tag)
    paywall_cand = {
        "candidate_id": "doi:10.1000/paywalled",
        "title": "Paywalled Paper",
        "authors": ["Alan Turing"],
        "year": 2023,
        "doi": "10.1000/paywalled",
        "abstract": "Abstract only fallback.",
        "open_access": False,
        "pdf_urls": ["https://publisher.example/blocked.pdf"],
        "pdf_status": "paywall",
        "sources": ["openalex"],
    }
    d3 = client.post(
        f"/api/projects/{project_id}/papers/import-discover",
        json={"candidate": paywall_cand},
    ).json()
    assert d3["pdf_downloaded"] is False
    assert d3["pdf_source"] == "none"
    assert d3["already_existed"] is False
    assert "metadata-only" in d3["paper"]["tags"]


# ---------- Settings Masking & Deep Merge ----------
def test_academic_search_settings_masking_and_unpaywall_default(client: TestClient) -> None:
    repo = _repo()
    # Simulate an older DB row missing unpaywall_enabled
    with repo.db.connection() as conn:
        conn.execute(
            "UPDATE app_settings SET value_json = ? WHERE key = 'academic_search'",
            (
                json.dumps(
                    {
                        "openalex": {"api_key": "oa-secret-1234"},
                        "semantic_scholar": {"api_key": "s2-secret-5678"},
                        "crossref_email": "me@example.edu",
                    }
                ),
            ),
        )

    fetched = client.get("/api/settings").json()["academic_search"]
    assert fetched["unpaywall_enabled"] is True
    assert fetched["crossref_email"] == "me@example.edu"
    assert fetched["openalex"]["api_key"] == "••••••••1234"
    assert fetched["openalex"]["has_api_key"] is True
    assert fetched["semantic_scholar"]["api_key"] == "••••••••5678"
    assert fetched["semantic_scholar"]["has_api_key"] is True
    assert "oa-secret-1234" not in json.dumps(fetched)
    assert "s2-secret-5678" not in json.dumps(fetched)

    # Toggle unpaywall_enabled=False without losing API keys
    patched = client.patch(
        "/api/settings", json={"academic_search": {"unpaywall_enabled": False}}
    ).json()["academic_search"]
    assert patched["unpaywall_enabled"] is False
    stored = repo.get_all_settings()["academic_search"]
    assert stored["unpaywall_enabled"] is False
    assert stored["openalex"]["api_key"] == "oa-secret-1234"
    assert stored["semantic_scholar"]["api_key"] == "s2-secret-5678"
