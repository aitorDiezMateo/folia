"""Token and cost optimisation: prompt caching, usage ledger, lazy and cheaper generation. Offline."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend.db.database import Database, set_db
from backend.db.models import PaperOut, PaperSectionOut
from backend.db.repositories import Repository
from backend.llm.generators import (
    _apply_html_patches,
    _notation_context,
    _skimming_context,
    refine_studio_artifact,
    translate_cached_block,
)
from backend.llm.providers import LLMResponse, LLMRouter, UsageInfo, estimate_cost_usd
from backend.main import create_app

SETTINGS = {"providers": {"anthropic": {"enabled": True, "api_key": "test-key"}}}
LONG_CONTEXT = "Paper context. " * 400
USAGE = {
    "input_tokens": 100,
    "output_tokens": 40,
    "cache_creation_input_tokens": 200,
    "cache_read_input_tokens": 700,
}


@pytest.fixture()
def client(tmp_path: Path) -> Iterator[TestClient]:
    set_db(Database(tmp_path / "test_folia.db", embedding_dim=384))
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture()
def repo(client: TestClient, tmp_path: Path) -> Repository:
    return Repository(Database(tmp_path / "test_folia.db", embedding_dim=384))


def _paper(client: TestClient, repo: Repository, contents: list[str]) -> PaperOut:
    paper = repo.create_paper(
        project_id=client.get("/api/projects").json()[0]["id"],
        title="Sparse Attention",
        authors=["A. Author"],
        year=2024,
        doi="",
        arxiv_id="",
        venue="",
        abstract="We propose sparse attention.",
        csl_json={},
        file_path="missing.pdf",
        short_summary="",
        page_count=3,
        parsed_markdown="",
    )
    repo.replace_sections(
        paper.id,
        [
            {"section_key": f"sec-{i + 1}", "title": f"{i + 1} Method part", "content": text}
            for i, text in enumerate(contents)
        ],
    )
    return paper


def _mock_http(monkeypatch: pytest.MonkeyPatch, handler: Any) -> list[dict[str, Any]]:
    bodies: list[dict[str, Any]] = []
    real_client = httpx.AsyncClient

    def recording(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return handler(request)

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(recording)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)
    return bodies


def _message(text: str, usage: dict[str, int] | None = None) -> httpx.Response:
    return httpx.Response(
        200, json={"content": [{"type": "text", "text": text}], "usage": usage or {}}
    )


def _sse(*events: dict[str, Any]) -> httpx.Response:
    body = "".join(f"data: {json.dumps(e)}\n\n" for e in events)
    return httpx.Response(200, content=body.encode())


def _fake_llm(monkeypatch: pytest.MonkeyPatch, reply: Any) -> list[dict[str, Any]]:
    """Replaces the provider; ``reply(kwargs)`` gives the answer text or None."""
    calls: list[dict[str, Any]] = []

    async def complete(self: LLMRouter, **kwargs: Any) -> LLMResponse | None:
        calls.append(kwargs)
        text = reply(kwargs)
        return None if text is None else LLMResponse(text=text, provider="fake", model="m")

    monkeypatch.setattr(LLMRouter, "complete", complete)
    monkeypatch.setattr(LLMRouter, "has_provider", lambda self, profile="balanced": True)
    return calls


# ---------- Anthropic payload ----------
async def test_long_context_is_a_cached_first_system_block(monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = _mock_http(monkeypatch, lambda r: _message("ok"))
    router = LLMRouter(SETTINGS)
    await router.complete(system="Task", prompt="Q", cached_context=LONG_CONTEXT)
    assert bodies[0]["system"] == [
        {"type": "text", "text": LONG_CONTEXT, "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "Task"},
    ]
    assert bodies[0]["messages"][0]["content"] == "Q"

    await router.complete(system="Task", prompt="Q", cached_context="short context")
    assert bodies[1]["system"] == "Task"
    assert bodies[1]["messages"][0]["content"].startswith("short context")
    assert bodies[1]["messages"][0]["content"].endswith("Q")


async def test_reasoning_controls(monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = _mock_http(monkeypatch, lambda r: _message("ok"))
    router = LLMRouter(SETTINGS)
    await router.complete(system="s", prompt="p", profile="fast", reasoning="none")
    assert bodies[0]["thinking"] == {"type": "disabled"} and "output_config" not in bodies[0]
    await router.complete(system="s", prompt="p", reasoning="low")
    assert bodies[1]["output_config"] == {"effort": "low"} and "thinking" not in bodies[1]
    # Sonnet 5.6 (the default balanced model) rejects "disabled", so it is never sent there.
    await router.complete(system="s", prompt="p", reasoning="none")
    assert bodies[2]["output_config"] == {"effort": "low"} and "thinking" not in bodies[2]


@pytest.mark.parametrize("stream", [False, True])
async def test_rejected_reasoning_is_retried_without_it(
    monkeypatch: pytest.MonkeyPatch, stream: bool
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if "output_config" in body or "thinking" in body:
            return httpx.Response(400, json={"error": {"message": "output_config: unsupported"}})
        if body.get("stream"):
            return _sse(
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "ok"}},
                {"type": "message_stop"},
            )
        return _message("ok")

    bodies = _mock_http(monkeypatch, handler)
    router = LLMRouter(SETTINGS)
    resp = await router.complete(system="s", prompt="p", long_output=stream)
    assert resp and resp.text == "ok" and len(bodies) == 2


async def test_unrelated_400_is_not_retried(monkeypatch: pytest.MonkeyPatch) -> None:
    bodies = _mock_http(
        monkeypatch, lambda r: httpx.Response(400, json={"error": {"message": "bad model"}})
    )
    assert await LLMRouter(SETTINGS).complete(system="s", prompt="p") is None
    assert len(bodies) == 1


# ---------- Usage ledger ----------
def test_cost_estimates() -> None:
    usage = UsageInfo(1_000_000, 1_000_000, 1_000_000, 1_000_000)
    assert estimate_cost_usd("anthropic", "claude-sonnet-5-6", usage) == pytest.approx(
        2 + 10 + 2.5 + 0.2
    )
    assert estimate_cost_usd("anthropic", "claude-3-opus", usage) == pytest.approx(
        15 + 75 + 18.75 + 1.5
    )
    for provider in ("ollama", "lmstudio", "cli_claude", "cli_gemini"):
        assert estimate_cost_usd(provider, "anything", usage) == 0.0


async def test_usage_is_recorded_and_summarised(
    client: TestClient, repo: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if json.loads(request.content).get("stream"):
            start = {**USAGE, "output_tokens": 1}
            return _sse(
                {"type": "message_start", "message": {"usage": start}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "hi"}},
                {"type": "message_delta", "delta": {}, "usage": {"output_tokens": 60}},
                {"type": "message_stop"},
            )
        return _message("ok", USAGE)

    _mock_http(monkeypatch, handler)
    router = LLMRouter(SETTINGS, usage_recorder=repo.record_llm_usage, default_paper_id="p1")
    resp = await router.complete(system="s", prompt="p", operation="pre_reading")
    assert resp and resp.usage == UsageInfo(100, 40, 200, 700)

    stream = router.stream_complete(system="s", prompt="p", operation="rag_chat", paper_id="p2")
    assert stream
    assert [d async for d in stream[2]] == ["hi"]

    # An abandoned stream is billed too.
    aborted = router.stream_complete(system="s", prompt="p", operation="rag_chat")
    assert aborted
    await anext(aborted[2])
    await aborted[2].aclose()

    summary = client.get("/api/usage").json()
    totals = summary["totals"]
    assert totals["calls"] == 3 and totals["output_tokens"] == 40 + 60 + 1
    assert totals["cache_read_tokens"] == 2100 and totals["cache_hit_rate"] == 0.7
    assert totals["estimated_cost_usd"] > 0
    assert {o["operation"]: o["calls"] for o in summary["by_operation"]} == {
        "pre_reading": 1,
        "rag_chat": 2,
    }
    assert summary["by_model"][0]["model"] == "claude-sonnet-5-6"
    assert len(summary["recent"]) == 3 and summary["recent"][0]["created_at"]
    assert client.get("/api/usage", params={"paper_id": "p2"}).json()["totals"]["calls"] == 1

    assert client.delete("/api/usage").json() == {"cleared": 3}
    empty = client.get("/api/usage").json()
    assert empty["totals"]["calls"] == 0 and empty["totals"]["cache_hit_rate"] == 0.0


async def test_broken_ledger_does_not_break_the_call(monkeypatch: pytest.MonkeyPatch) -> None:
    _mock_http(monkeypatch, lambda r: _message("ok", USAGE))

    def broken(**kwargs: Any) -> None:
        raise RuntimeError("disk full")

    resp = await LLMRouter(SETTINGS, usage_recorder=broken).complete(system="s", prompt="p")
    assert resp and resp.text == "ok"


# ---------- Lazy pre-reading, translation, batching ----------
PRE_READING = {
    "plain_language_brief": {"problem": "a", "proposal": "b", "core_idea": "c", "key_results": "d"},
    "prerequisites": [{"id": "prereq-1", "name": "Attention", "deep_dive_markdown": ""}],
    "novelty_delta": {"before": "x", "now": "y", "key_shift": "z"},
}


def test_deep_dive_is_written_once_and_cached(
    client: TestClient, repo: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper = _paper(client, repo, ["Sparse attention selects keys."])
    calls = _fake_llm(
        monkeypatch,
        lambda kw: (
            "## Primer" if kw["operation"] == "prerequisite_deep_dive" else json.dumps(PRE_READING)
        ),
    )
    block = client.post(f"/api/papers/{paper.id}/pre-reading", json={}).json()
    assert block["content"]["prerequisites"][0]["deep_dive_markdown"] == ""

    url = f"/api/papers/{paper.id}/prerequisites/prereq-1/deep-dive"
    first = client.post(url, json={}).json()
    second = client.post(url, json={}).json()
    assert first["deep_dive_markdown"] == second["deep_dive_markdown"] == "## Primer"
    assert [c["operation"] for c in calls] == ["pre_reading", "prerequisite_deep_dive"]
    assert calls[1]["cached_context"] == calls[0]["cached_context"]
    cached = client.post(f"/api/papers/{paper.id}/pre-reading", json={}).json()
    assert cached["content"]["prerequisites"][0]["deep_dive_markdown"] == "## Primer"
    assert client.post(url.replace("prereq-1", "nope"), json={}).status_code == 404


def test_other_language_is_translated_with_the_fast_profile(
    client: TestClient, repo: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper = _paper(client, repo, ["Sparse attention selects keys."])
    spanish = json.loads(json.dumps(PRE_READING))
    spanish["plain_language_brief"]["problem"] = "problema"
    calls = _fake_llm(
        monkeypatch,
        lambda kw: json.dumps(spanish if kw["operation"] == "translate_block" else PRE_READING),
    )
    url = f"/api/papers/{paper.id}/pre-reading"
    client.post(url, json={"language": "en"})
    translated = client.post(url, json={"language": "es"}).json()
    assert translated["content"]["plain_language_brief"]["problem"] == "problema"
    assert [(c["profile"], c["reasoning"]) for c in calls] == [
        ("balanced", "low"),
        ("fast", "none"),
    ]


async def test_translation_that_changes_structure_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    source = {"nodes": [{"id": "n1", "label": "Encoder", "page_number": 2}]}
    broken = {"nodes": [{"id": "n2", "label": "Codificador", "page_number": 2}]}
    _fake_llm(monkeypatch, lambda kw: json.dumps(broken))
    assert (
        await translate_cached_block(
            LLMRouter(SETTINGS), block_type="x", content=source, target_language="es"
        )
        is None
    )


def test_short_sections_share_one_call(
    client: TestClient, repo: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper = _paper(client, repo, [f"Short section {i}. " * 25 for i in range(3)])
    entry = {"title": "T", "level1_bullets": ["b"], "level2_markdown": "m", "key_takeaway": "k"}
    calls = _fake_llm(
        monkeypatch,
        lambda kw: json.dumps({"sections": {f"sec-{i}": entry for i in (1, 2, 3)}}),
    )
    blocks = client.post(f"/api/papers/{paper.id}/prepare-sections", json={}).json()
    assert [b["section_id"] for b in blocks] == ["sec-1", "sec-2", "sec-3"]
    assert len(calls) == 1 and calls[0]["operation"] == "easy_read_batch"


def test_sections_missing_from_a_batch_are_generated_alone(
    client: TestClient, repo: Repository, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper = _paper(client, repo, [f"Short section {i}. " * 25 for i in range(3)])
    entry = {"level2_markdown": "m"}
    calls = _fake_llm(
        monkeypatch,
        lambda kw: json.dumps(
            {"sections": {"sec-1": entry}} if kw["operation"] == "easy_read_batch" else entry
        ),
    )
    blocks = client.post(f"/api/papers/{paper.id}/prepare-sections", json={}).json()
    assert len(blocks) == 3
    assert [c["operation"] for c in calls] == ["easy_read_batch", "easy_read", "easy_read"]


# ---------- Patch refinement ----------
DOCUMENT = "<!DOCTYPE html><html><body><h1>Old</h1>" + "<p>filler</p>" * 300 + "</body></html>"


def test_apply_html_patches() -> None:
    patched = _apply_html_patches(DOCUMENT, [{"search": "<h1>Old</h1>", "replace": "<h1>New</h1>"}])
    assert patched and "<h1>New</h1>" in patched and "<h1>Old</h1>" not in patched
    for patches in (
        [],
        [{"search": "missing", "replace": "x"}],
        [{"search": "<p>filler</p>", "replace": "x"}],  # ambiguous
        [{"search": DOCUMENT, "replace": "plain text"}],  # no longer a document
    ):
        assert _apply_html_patches(DOCUMENT, patches) is None


@pytest.mark.parametrize("matches", [True, False])
async def test_refine_patches_or_falls_back_once(
    monkeypatch: pytest.MonkeyPatch, matches: bool
) -> None:
    search = "<h1>Old</h1>" if matches else "<h1>Nope</h1>"

    def reply(kw: dict[str, Any]) -> str:
        if kw["operation"] == "refine_patch":
            return json.dumps(
                {"mode": "patch", "patches": [{"search": search, "replace": "<h1>Patched</h1>"}]}
            )
        return json.dumps({"html_code": "<!DOCTYPE html><html><body>Full</body></html>"})

    calls = _fake_llm(monkeypatch, reply)
    result = await refine_studio_artifact(
        LLMRouter(SETTINGS),
        kind="custom_lab",
        current_data={"title": "Lab", "html_code": DOCUMENT},
        instruction="Rename the heading",
        context_text="",
    )
    assert ("Patched" if matches else "Full") in result["html_code"]
    assert result["title"] == "Lab" and "note" not in result
    expected = [("refine_patch", "balanced")]
    if not matches:
        expected.append(("refine_artifact", "frontier"))
    assert [(c["operation"], c["profile"]) for c in calls] == expected


# ---------- Filtered context ----------
def _section(title: str, content: str, order: int = 0) -> PaperSectionOut:
    return PaperSectionOut(
        id=f"s{order}",
        paper_id="p",
        section_key=f"sec-{order}",
        title=title,
        level=1,
        page_start=1,
        page_end=1,
        content=content,
        order_index=order,
    )


def test_glossary_and_skimming_contexts_are_filtered_and_capped(client: TestClient) -> None:
    math = "\n\n".join(f"We set d_k = {i} for the Query Key Value (QKV) layer." for i in range(600))
    sections = [
        _section("3 Method", math + "\n\nPLAINPARAGRAPH has only words.", 0),
        _section("2 Related Work", "UNRELATEDMARKER prose. " * 2000, 1),
    ]
    notation = _notation_context(sections)
    assert len(notation) <= 16000 and "d_k" in notation
    assert "PLAINPARAGRAPH" not in notation and "UNRELATEDMARKER" not in notation

    sparse = _notation_context([_section("Intro", "SPARSE_MARKER only words here.")])
    assert "SPARSE_MARKER" in sparse

    paper = PaperOut.model_construct(abstract="ABSTRACT_MARKER")
    skimming = _skimming_context(paper, sections)
    assert len(skimming) <= 16000
    assert "ABSTRACT_MARKER" in skimming and "UNRELATEDMARKER" not in skimming
