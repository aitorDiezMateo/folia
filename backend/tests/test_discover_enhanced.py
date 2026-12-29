"""Offline tests for AI-assisted conceptual Discover search, local co-search, and recommendations."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.api import routes
from backend.db.database import Database, set_db
from backend.db.models import ProjectCreate, SearchHit
from backend.db.repositories import Repository
from backend.discover import clients, service
from backend.llm.generators import (
    analyze_and_rerank_discover_candidates,
    plan_discover_queries,
    rerank_discover_candidates,
)
from backend.llm.providers import LLMRouter
from backend.main import create_app


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    instance = Database(tmp_path / "discover_enhanced_test.db", embedding_dim=384)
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
                    "api_key": "sk-test-enhanced-9999",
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
            "usage": {"input_tokens": 140, "output_tokens": 80},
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


def _make_candidate(
    idx: int,
    *,
    title: str,
    year: int = 2024,
    citations: int = 42,
    doi: str = "",
    arxiv_id: str = "",
    abstract: str = "Abstract text.",
) -> dict[str, Any]:
    return {
        "candidate_id": f"c-{idx}",
        "title": title,
        "authors": ["Alice Smith", "Bob Jones"],
        "year": year,
        "venue": "NeurIPS",
        "doi": doi,
        "arxiv_id": arxiv_id,
        "s2_paper_id": f"s2-{idx}",
        "openalex_id": f"W{1000 + idx}",
        "abstract": abstract,
        "tldr": "",
        "citation_count": citations,
        "url": f"https://example.org/{idx}",
        "open_access": True,
        "pdf_urls": [],
        "pdf_status": "paywall",
        "sources": ["openalex"],
        "in_library": False,
        "library_paper_id": None,
        "relevance_score": None,
        "why_relevant": "",
    }


class _FakeRAG:
    def __init__(self, hits: list[SearchHit]) -> None:
        self._hits = hits

    async def hybrid_search(self, **kwargs: Any) -> list[SearchHit]:
        return list(self._hits)


def test_plan_discover_queries_multi_facet_and_offline_fallback(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo()
    offline_plan = asyncio.run(
        plan_discover_queries(
            LLMRouter(repo.get_all_settings()),
            "Uso de agentes LLM para el mantenimiento de modelos de predicción a largo plazo",
            language="es",
        )
    )
    assert offline_plan["generated_by"] == "local-extractor"
    assert offline_plan["concepts"] == []
    assert len(offline_plan["queries"]) == 1

    _enable_anthropic(client)
    seen_system: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content.decode("utf-8"))
        seen_system.append(str(body.get("system") or ""))
        return _anthropic_message(
            json.dumps(
                {
                    "concepts": ["LLM agents", "long-term forecasting", "model maintenance"],
                    "queries": [
                        "LLM agents long-term forecasting model maintenance",
                        "automated ML model drift monitoring LLM agents",
                        "time series forecasting continual retraining automation",
                    ],
                    "year_from": 2023,
                    "year_to": None,
                    "open_access_only": False,
                    "intent_summary": "Busca agentes LLM orientados a mantener modelos de predicción.",
                }
            )
        )

    import backend.llm.providers as providers_mod

    _mock_async_client(monkeypatch, providers_mod, handler)
    plan = asyncio.run(
        plan_discover_queries(
            LLMRouter(repo.get_all_settings()),
            "Uso de agentes LLM para el mantenimiento de modelos de predicción a largo plazo",
            language="es",
        )
    )
    assert "search planner" in seen_system[0].lower()
    assert len(plan["concepts"]) == 3
    assert len(plan["queries"]) == 3
    assert plan["year_from"] == 2023


def test_analyze_and_rerank_honesty_guardrails_and_compat(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo()
    _enable_anthropic(client)
    import backend.llm.providers as providers_mod

    # 0 candidates -> deterministic honest "none" verdict without calling LLM
    ranked_empty, by_empty, assess_empty = asyncio.run(
        analyze_and_rerank_discover_candidates(
            LLMRouter(repo.get_all_settings()),
            "LLM agents for turbine blade forecasting",
            [],
            language="es",
            concepts=["LLM agents", "turbine blade", "forecasting"],
        )
    )
    assert ranked_empty == []
    assert by_empty == ""
    assert assess_empty["coverage"] == "none"
    assert assess_empty["generated_by"] == "deterministic"
    assert len(assess_empty["follow_up_queries"]) >= 2

    candidates = [
        _make_candidate(1, title="Generic Chatbot Survey", year=2024),
        _make_candidate(2, title="Time Series Drift Detection", year=2023),
    ]

    # LLM dishonestly claims "high" coverage even though scores are low & adjacent
    def dishonest_handler(req: httpx.Request) -> httpx.Response:
        return _anthropic_message(
            json.dumps(
                {
                    "coverage": "high",
                    "summary": "No paper combines both concepts directly.",
                    "gap_note": "No study pairs LLM agents with long-term forecast maintenance.",
                    "follow_up_queries": ["autonomous MLops agents", "forecast model drift"],
                    "rankings": [
                        {
                            "id": "P01",
                            "relevance_score": 0.32,
                            "match_type": "adjacent",
                            "why_relevant": "Covers LLM agents generally.",
                        },
                        {
                            "id": "P02",
                            "relevance_score": 0.41,
                            "match_type": "adjacent",
                            "why_relevant": "Covers drift detection without LLM agents.",
                        },
                    ],
                }
            )
        )

    _mock_async_client(monkeypatch, providers_mod, dishonest_handler)
    ranked, reranked_by, assessment = asyncio.run(
        analyze_and_rerank_discover_candidates(
            LLMRouter(repo.get_all_settings()),
            "LLM agents maintaining long-term forecasting models",
            candidates,
            language="en",
        )
    )
    assert reranked_by.startswith("anthropic/")
    assert assessment["coverage"] == "partial"  # downgraded from dishonest "high"
    assert assessment["direct_count"] == 0
    assert assessment["adjacent_count"] == 2
    assert ranked[0]["match_type"] == "adjacent"

    # Legacy wrapper MUST still return a 2-tuple
    compat_ranked, compat_by = asyncio.run(
        rerank_discover_candidates(
            LLMRouter(repo.get_all_settings()),
            "LLM agents maintaining long-term forecasting models",
            candidates,
            language="en",
        )
    )
    assert len(compat_ranked) == 2
    assert compat_by.startswith("anthropic/")


def test_local_matches_filters_vector_noise_and_keeps_real_hits(
    db: Database,
) -> None:
    repo = Repository(db)
    project = repo.create_project(ProjectCreate(name="Energy Forecasting"))
    paper = repo.create_paper(
        paper_id="p-stlf",
        project_id=project.id,
        title="Hybrid Short-Term Load Forecasting in Commercial Buildings",
        authors=["Aitor Diez"],
        year=2026,
        doi="",
        arxiv_id="",
        venue="ITISE",
        abstract="Hybrid machine learning approach for forecasting building load.",
        csl_json={},
        file_path="",
        page_count=8,
        parsed_markdown="",
        short_summary="",
    )

    # Low vector-only score (<=0.0164) on an unrelated query -> MUST be filtered out
    noisy_rag = _FakeRAG(
        [
            SearchHit(
                chunk_id="c1",
                paper_id=paper.id,
                paper_title=paper.title,
                section_title="Introduction",
                page_number=2,
                chunk_type="text",
                content="Building electricity demand exhibits weekly seasonality.",
                score=0.0161,
            )
        ]
    )
    unrelated_matches = asyncio.run(
        service._find_local_matches(
            repo, noisy_rag, "quantum error correction surface codes"
        )
    )
    assert unrelated_matches == []

    # Same title stored in a second project -> deduplicate to 1 entry keeping best score
    proj_two = repo.create_project(ProjectCreate(name="Second Lab"))
    paper_dup = repo.create_paper(
        paper_id="p-stlf-dup",
        project_id=proj_two.id,
        title=paper.title,
        authors=["Aitor Diez"],
        year=2026,
        doi="",
        arxiv_id="",
        venue="ITISE",
        abstract="Hybrid machine learning approach for forecasting building load.",
        csl_json={},
        file_path="",
        page_count=8,
        parsed_markdown="",
        short_summary="",
    )
    dup_rag = _FakeRAG(
        [
            SearchHit(
                chunk_id="d1",
                paper_id=paper.id,
                paper_title=paper.title,
                section_title="Intro",
                page_number=3,
                chunk_type="text",
                content="Short-term load forecasting in commercial buildings.",
                score=0.025,
            ),
            SearchHit(
                chunk_id="d2",
                paper_id=paper_dup.id,
                paper_title=paper_dup.title,
                section_title="Results",
                page_number=9,
                chunk_type="text",
                content="Short-term load forecasting in commercial buildings results.",
                score=0.031,
            ),
        ]
    )
    dup_matches = asyncio.run(
        service._find_local_matches(
            repo, dup_rag, "short-term load forecasting in commercial buildings"
        )
    )
    assert len(dup_matches) == 1
    assert dup_matches[0]["paper_id"] == paper_dup.id
    assert dup_matches[0]["page_number"] == 9

    # Real topical overlap OR cross-lingual extra_query overlap -> MUST be kept
    real_matches = asyncio.run(
        service._find_local_matches(
            repo, noisy_rag, "short-term load forecasting in commercial buildings"
        )
    )
    assert len(real_matches) == 1
    assert real_matches[0]["paper_id"] == paper.id
    assert real_matches[0]["page_number"] == 2
    assert real_matches[0]["project_name"] == "Energy Forecasting"

    # High RRF score inside References section -> MUST be excluded
    refs_rag = _FakeRAG(
        [
            SearchHit(
                chunk_id="ref1",
                paper_id=paper.id,
                paper_title=paper.title,
                section_title="References",
                page_number=10,
                chunk_type="text",
                content="topological quantum neural networks ant migration prediction",
                score=0.0323,
            )
        ]
    )
    assert (
        asyncio.run(
            service._find_local_matches(
                repo,
                refs_rag,
                "topological quantum neural networks ant migration prediction",
            )
        )
        == []
    )

    # High RRF score matching only 2 of 6 generic tokens -> MUST be rejected
    partial_rag = _FakeRAG(
        [
            SearchHit(
                chunk_id="p1",
                paper_id=paper.id,
                paper_title="Attention Is All You Need",
                section_title="Introduction",
                page_number=2,
                chunk_type="text",
                content="Recurrent neural networks and attention layers.",
                score=0.031,
            )
        ]
    )
    assert (
        asyncio.run(
            service._find_local_matches(
                repo,
                partial_rag,
                "topological quantum neural networks ant migration",
            )
        )
        == []
    )

    # Cross-lingual extra_query overlap -> MUST be kept
    cross_rag = _FakeRAG(
        [
            SearchHit(
                chunk_id="c2",
                paper_id=paper.id,
                paper_title=paper.title,
                section_title="Results",
                page_number=5,
                chunk_type="text",
                content="Hybrid load forecasting accuracy stays robust under shift.",
                score=0.0285,
            )
        ]
    )
    cross_matches = asyncio.run(
        service._find_local_matches(
            repo,
            cross_rag,
            "predicción energética en edificios",
            extra_query="hybrid load forecasting buildings",
        )
    )
    assert len(cross_matches) == 1
    assert cross_matches[0]["page_number"] == 5

    # Direct arXiv identifier matches local paper (ignoring version suffix)
    attn_paper = repo.create_paper(
        paper_id="p-attn",
        project_id=project.id,
        title="Attention Is All You Need",
        authors=["Vaswani"],
        year=2017,
        doi="",
        arxiv_id="1706.03762v7",
        venue="NeurIPS",
        abstract="Transformer architecture.",
        csl_json={},
        file_path="",
        page_count=15,
        parsed_markdown="",
        short_summary="Introduces the Transformer.",
    )
    arxiv_matches = asyncio.run(service._find_local_matches(repo, None, "1706.03762"))
    assert len(arxiv_matches) == 1
    assert arxiv_matches[0]["paper_id"] == attn_paper.id
    assert arxiv_matches[0]["score"] == 1.0


def test_s2_recommendations_post_client(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(
            {
                "method": req.method,
                "url": str(req.url),
                "body": json.loads(req.content.decode("utf-8")),
                "key": req.headers.get("x-api-key", ""),
            }
        )
        return httpx.Response(
            200,
            json={
                "recommendedPapers": [
                    {
                        "paperId": "rec-1",
                        "title": "Continual Learning for Time Series Forecasting",
                        "authors": [{"name": "Jane Doe"}],
                        "year": 2025,
                        "venue": "ICML",
                        "citationCount": 48,
                        "externalIds": {"DOI": "10.1000/rec1"},
                        "abstract": "Online adaptation for forecasting models.",
                    }
                ]
            },
        )

    _mock_async_client(monkeypatch, clients, handler)
    results = asyncio.run(
        clients.get_semantic_scholar_recommendations(
            ["DOI:10.1000/seed1", "ARXIV:1706.03762", "DOI:10.1000/seed1"],
            api_key="s2-test-key",
            limit=10,
        )
    )
    assert len(results) == 1
    assert results[0]["title"] == "Continual Learning for Time Series Forecasting"
    assert seen[0]["method"] == "POST"
    assert "/recommendations/v1/papers/" in seen[0]["url"]
    assert "tldr" not in seen[0]["url"]
    assert seen[0]["key"] == "s2-test-key"
    assert seen[0]["body"]["positivePaperIds"] == ["DOI:10.1000/seed1", "ARXIV:1706.03762"]
    assert seen[0]["body"]["negativePaperIds"] == []


def test_recommend_for_project_modes_cache_and_invalidation(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo()

    # 1) Blank starter project (including real default description) -> mode="starter", zero external calls
    blank = repo.create_project(
        ProjectCreate(name="General Research", description="Default local-first research workspace")
    )
    res_blank = client.get(f"/api/discover/recommendations?project_id={blank.id}")
    assert res_blank.status_code == 200
    body_blank = res_blank.json()
    assert body_blank["mode"] == "starter"
    assert body_blank["candidates"] == []

    # Unknown project -> 404
    assert client.get("/api/discover/recommendations?project_id=does-not-exist").status_code == 404

    # 2) Description-only project -> mode="project_profile"
    desc_proj = repo.create_project(
        ProjectCreate(name="TFG IA", description="LLM agents for automated ML model training")
    )
    oa_calls = 0

    async def fake_oa_search(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        nonlocal oa_calls
        oa_calls += 1
        return [
            _make_candidate(
                10,
                title="AutoML-Agent: Full-Pipeline Autonomous ML Engineering",
                year=2025,
                citations=120,
                doi="10.1000/automl-agent",
            )
        ]

    async def fake_arxiv_search(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            _make_candidate(
                11,
                title="Self-Healing Forecasting Pipelines",
                year=2026,
                citations=15,
                arxiv_id="2601.00001",
            )
        ]

    async def fake_s2_recs(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            _make_candidate(
                12,
                title="Agentic Model Maintenance",
                year=2025,
                citations=250,
                doi="10.1000/agentic-maint",
            ),
            _make_candidate(
                13,
                title="Seed Paper Already Owned",
                year=2024,
                citations=500,
                doi="10.1000/already-in-lib",
            ),
        ]

    async def fake_oa_graph(*args: Any, **kwargs: Any) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
        return None, []

    monkeypatch.setattr(service, "search_openalex", fake_oa_search)
    monkeypatch.setattr(service, "search_arxiv", fake_arxiv_search)
    monkeypatch.setattr(service, "get_semantic_scholar_recommendations", fake_s2_recs)
    monkeypatch.setattr(service, "get_openalex_graph", fake_oa_graph)

    r_profile = client.get(f"/api/discover/recommendations?project_id={desc_proj.id}&language=es")
    assert r_profile.status_code == 200
    profile_body = r_profile.json()
    assert profile_body["mode"] == "project_profile"
    assert profile_body["cached"] is False
    assert len(profile_body["suggested_queries"]) >= 2
    assert len(profile_body["candidates"]) >= 2
    assert all(c.get("reason_kind") for c in profile_body["candidates"])

    # Second call hits 24h cache
    calls_before = oa_calls
    r_profile_cached = client.get(f"/api/discover/recommendations?project_id={desc_proj.id}&language=es")
    assert r_profile_cached.status_code == 200
    assert r_profile_cached.json()["cached"] is True
    assert oa_calls == calls_before

    # 3) Adding a paper changes fingerprint, switches to "library_seeds", and excludes owned paper
    repo.create_paper(
        paper_id="seed-owned",
        project_id=desc_proj.id,
        title="Seed Paper Already Owned",
        authors=["Author A"],
        year=2024,
        doi="10.1000/already-in-lib",
        arxiv_id="",
        venue="ICLR",
        abstract="",
        csl_json={},
        file_path="",
        page_count=10,
        parsed_markdown="",
        short_summary="",
    )
    r_seeded = client.get(f"/api/discover/recommendations?project_id={desc_proj.id}&language=es")
    assert r_seeded.status_code == 200
    seeded_body = r_seeded.json()
    assert seeded_body["mode"] == "library_seeds"
    assert seeded_body["cached"] is False
    assert seeded_body["seed_count"] == 1
    assert all(c["doi"] != "10.1000/already-in-lib" for c in seeded_body["candidates"])


def test_discover_search_route_returns_assessment_and_local_matches(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo()
    proj = repo.create_project(ProjectCreate(name="Forecasting Lab"))
    paper = repo.create_paper(
        paper_id="local-p1",
        project_id=proj.id,
        title="Short-Term Load Forecasting with Transformers",
        authors=["Ada Lovelace"],
        year=2025,
        doi="",
        arxiv_id="",
        venue="NeurIPS",
        abstract="Transformer models for load forecasting.",
        csl_json={},
        file_path="",
        page_count=12,
        parsed_markdown="",
        short_summary="",
    )

    async def fake_oa_search(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return [
            _make_candidate(
                20,
                title="Attention Mechanisms for Load Forecasting",
                year=2025,
                citations=30,
                doi="10.1000/attn-load",
            )
        ]

    async def fake_empty(*args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        return []

    monkeypatch.setattr(service, "search_openalex", fake_oa_search)
    monkeypatch.setattr(service, "search_semantic_scholar", fake_empty)
    monkeypatch.setattr(service, "search_arxiv", fake_empty)

    fake_rag = _FakeRAG(
        [
            SearchHit(
                chunk_id="lc1",
                paper_id=paper.id,
                paper_title=paper.title,
                section_title="Methodology",
                page_number=4,
                chunk_type="text",
                content="We apply Transformer attention to short-term load forecasting.",
                score=0.031,
            )
        ]
    )
    client.app.dependency_overrides[routes.get_rag] = lambda: fake_rag
    try:
        resp = client.post(
            "/api/discover/search",
            json={
                "query": "transformer load forecasting",
                "mode": "ai",
                "language": "es",
            },
        )
    finally:
        client.app.dependency_overrides.pop(routes.get_rag, None)

    assert resp.status_code == 200
    data = resp.json()
    assert data["assessment"] is not None
    assert data["assessment"]["coverage"] in ("high", "partial", "none")
    assert len(data["local_matches"]) == 1
    assert data["local_matches"][0]["paper_id"] == paper.id
    assert data["local_matches"][0]["page_number"] == 4
