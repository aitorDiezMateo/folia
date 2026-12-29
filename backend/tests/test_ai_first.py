"""Parser heuristics, ingestion endpoints and SSE streaming. Fully offline."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.api import routes
from backend.db.database import Database, set_db
from backend.db.models import ChatRequest, PaperSectionOut
from backend.db.repositories import Repository
from backend.ingestion.chunker import chunk_paper_sections
from backend.ingestion.parser import (
    clean_extracted_text,
    find_doi,
    fix_mojibake,
    is_placeholder_doi,
    parse_pdf,
)
from backend.llm.generators import _sections_digest, local_rag_answer
from backend.llm.providers import LLMRouter
from backend.main import create_app
from backend.rag.engine import HybridRAGEngine

TITLE = "Hybrid Machine Learning for Short-Term Load Forecasting"
ABSTRACT_START = "The building sector accounts for a large share of demand"


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    set_db(Database(tmp_path / "test_folia.db", embedding_dim=384))
    with TestClient(create_app()) as c:
        yield c


def _write(page: pymupdf.Page, x: float, y: float, lines: list[str], size: float = 10, font: str = "helv") -> float:
    for line in lines:
        page.insert_text((x, y), line, fontsize=size, fontname=font)
        y += size * 1.4
    return y


def _journal_pdf(path: Path) -> Path:
    """MDPI-like: running header, placeholder DOI, margin line numbers, "1." references."""
    doc = pymupdf.open()
    doc.new_page()
    doc.new_page()
    pages = [doc[0], doc[1]]  # new_page() invalidates earlier page handles
    for number, page in enumerate(pages, start=1):
        _write(page, 36, 30, [f"Eng. Proc. 2026, x, x FOR PEER REVIEW {number} of 2"], size=8)
        _write(page, 420, 820, ["https://doi.org/10.3390/xxxxx"], size=9)
        for i in range(10):
            _write(page, 570, 100 + i * 30, [str((number - 1) * 10 + i + 1)], size=8)

    first = pages[0]
    _write(first, 36, 80, ["Article"], font="heit")
    _write(first, 36, 110, ["Hybrid Machine Learning for Short-Term Load Fore-", "casting"], size=18, font="hebo")
    _write(first, 36, 170, ["Ada Lovelace, Alan Turing and Grace Hopper"], font="hebo")
    _write(first, 36, 190, ["Institute of Technology, University of Deusto, Bilbao, Spain"], size=8)
    _write(first, 166, 230, ["Abstract"], font="hebo")
    _write(
        first,
        166,
        250,
        [
            f"{ABSTRACT_START} and makes fore-",
            "casting essential for operators. This study proposes a hybrid",
            "framework that decouples load shapes from magnitude.",
        ],
    )
    _write(first, 166, 310, ["Keywords: forecasting, buildings"])
    _write(first, 166, 350, ["1. Introduction"], size=12, font="hebo")
    _write(first, 166, 370, ["Forecasting matters for short-term planning of energy [1, 2]."])
    _write(first, 166, 410, ["2.2 Pattern identification"], font="heit")
    _write(first, 166, 430, ["Clustering groups recurring daily profiles into archetypes."])

    second = pages[1]
    _write(second, 36, 80, ["References"], size=12, font="hebo")
    _write(second, 36, 100, ["1."], size=9)
    _write(second, 57, 100, ["UNEP. Global Status Report. Available online: https://unep.org/global-", "status-report (accessed 2025)."], size=9)
    _write(second, 36, 140, ["2."], size=9)
    _write(second, 57, 140, ["Purohit, S. Front-Loading Net Zero; Paris, France, 2021."], size=9)
    _write(second, 36, 180, ["Disclaimer/Publisher's Note: statements are those of the authors."], size=9)

    doc.set_metadata({"title": "Type of the Paper (Article", "author": "IEEE"})
    doc.save(str(path))
    doc.close()
    return path


def _ieee_pdf(path: Path) -> Path:
    """Two columns, "Abstract-" lead-in, placeholder metadata, "[n]" references."""
    doc = pymupdf.open()
    page = doc.new_page()
    _write(page, 70, 45, ["Adaptive Baseline Detection for Vehicle Charging"], size=20)
    for x, name, mail in ((60, "Marie Curie", "marie@example.org"), (340, "Niels Bohr", "niels@example.org")):
        _write(page, x, 90, [name, "Faculty of Engineering", "Bilbao, Spain", mail], size=9)
    left = [
        "Abstract- This paper introduces a detection method",
        "for charging intervals in household consumption data.",
        "It enforces temporal constraints on candidate events",
        "and rejects transient high power spikes reliably.",
        "Keywords- charging, detection",
        "I. INTRODUCTION",
    ]
    y = _write(page, 45, 180, left, size=9, font="hebo")
    _write(page, 45, y, [f"Left column body sentence number {i}." for i in range(12)], size=9)
    _write(page, 310, 180, [f"Right column body sentence number {i}." for i in range(14)], size=9)
    _write(page, 390, 400, ["REFERENCES"], size=10)
    _write(page, 310, 420, ["[1] A. Nekahi, \"Toward Green Renewable Energies,\"", "      Electrochemical Reviews, 2025."], size=8)
    _write(page, 310, 450, ["[2] J. Duggan, \"Recent Progress in Energy Systems,\" 2025."], size=8)
    doc.set_metadata({"title": "Paper Title (use style: paper title)", "author": "IEEE"})
    doc.save(str(path))
    doc.close()
    return path


def _upload(client: TestClient, pdf: Path, project_id: str | None = None) -> dict[str, Any]:
    project_id = project_id or client.get("/api/projects").json()[0]["id"]
    with open(pdf, "rb") as handle:
        response = client.post(
            f"/api/projects/{project_id}/papers/upload",
            files={"file": (pdf.name, handle, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    assert response.status_code == 200, response.text
    return response.json()


def _events(response: httpx.Response) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for frame in response.text.replace("\r\n", "\n").split("\n\n"):
        fields = dict(line.split(": ", 1) for line in frame.splitlines() if ": " in line)
        if "event" in fields:
            events.append((fields["event"], json.loads(fields["data"])))
    return events


# ---------- Parser ----------
def test_placeholder_dois_are_rejected() -> None:
    assert is_placeholder_doi("10.3390/xxxxx")
    assert is_placeholder_doi("10.1109/ACCESS.2024.0000000")
    assert not is_placeholder_doi("10.1038/s41586-021-03819-2")
    assert find_doi("https://doi.org/10.3390/xxxxx and doi: 10.3390/en14092345.") == "10.3390/en14092345"
    assert find_doi("https://doi.org/10.3390/xxxxx") == ""


def test_mojibake_is_repaired_only_when_needed() -> None:
    assert fix_mojibake("GarcÃ­a and DÃ­ez") == "García and Díez"
    assert fix_mojibake("itâ€™s") == "it’s"
    assert fix_mojibake("SÃO PAULO, García") == "SÃO PAULO, García"


def test_journal_layout_parsing(tmp_path: Path) -> None:
    doc = parse_pdf(_journal_pdf(tmp_path / "journal.pdf"))
    assert doc.title == TITLE
    assert doc.authors == ["Ada Lovelace", "Alan Turing", "Grace Hopper"]
    assert doc.year == 2026
    assert doc.doi == ""
    assert doc.abstract.startswith(f"{ABSTRACT_START} and makes forecasting essential")
    assert "Deusto" not in doc.abstract and "Keywords" not in doc.abstract
    assert "FOR PEER REVIEW" not in doc.full_markdown
    assert "xxxxx" not in doc.full_markdown
    titles = [s["title"] for s in doc.sections]
    assert titles[0] == "Abstract"
    assert "2.2 Pattern identification" in titles
    assert all(s["content"].strip() for s in doc.sections)
    assert [r["number"] for r in doc.references] == [1, 2]
    assert "https://unep.org/global-status-report" in doc.references[0]["raw"]
    assert "Disclaimer" not in doc.references[1]["raw"]


def test_two_column_layout_parsing(tmp_path: Path) -> None:
    doc = parse_pdf(_ieee_pdf(tmp_path / "ieee.pdf"))
    assert doc.title == "Adaptive Baseline Detection for Vehicle Charging"
    assert doc.authors == ["Marie Curie", "Niels Bohr"]
    assert doc.abstract.startswith("This paper introduces a detection method")
    assert doc.abstract.endswith("spikes reliably.")
    assert [r["number"] for r in doc.references] == [1, 2]
    assert doc.references[0]["raw"].endswith("Electrochemical Reviews, 2025.")


# ---------- Database ----------
def test_existing_database_gains_references_column(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    Database(path, embedding_dim=384)
    conn = sqlite3.connect(path)
    conn.execute("ALTER TABLE papers DROP COLUMN references_json")
    conn.commit()
    conn.close()
    with Database(path, embedding_dim=384).connection() as migrated:
        assert "references_json" in {r["name"] for r in migrated.execute("PRAGMA table_info(papers)")}


# ---------- Endpoints (no AI provider) ----------
def test_references_endpoint_and_backfill(client: TestClient, tmp_path: Path) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    url = f"/api/papers/{paper['id']}/references"
    assert [r["number"] for r in client.get(url).json()["references"]] == [1, 2]

    with routes.get_db().connection() as conn:  # a row ingested before the column existed
        conn.execute("UPDATE papers SET references_json = ''")
    assert len(client.get(url).json()["references"]) == 2
    assert client.get("/api/papers/nope/references").status_code == 404


def test_citation_card_prefers_extracted_references(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fake_lookup(query: str, local_papers: list[Any], enable_remote: bool = True) -> dict[str, Any]:
        return {"found": False, "title": query}

    monkeypatch.setattr(routes, "lookup_citation_info", fake_lookup)
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    card = client.get(f"/api/papers/{paper['id']}/citation-card", params={"ref_number": 2}).json()
    assert card["raw_reference"].startswith("Purohit, S.")


def test_suggested_questions_fallback(client: TestClient, tmp_path: Path) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    questions = client.get(f"/api/papers/{paper['id']}/suggested-questions").json()["questions"]
    assert 3 <= len(questions) <= 4
    assert TITLE in questions[0]
    spanish = client.get(f"/api/papers/{paper['id']}/suggested-questions?language=es").json()
    assert spanish["questions"][0].startswith("¿")


def test_prepare_sections_is_cached(client: TestClient, tmp_path: Path) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    url = f"/api/papers/{paper['id']}/prepare-sections"
    first = client.post(url, json={"language": "en"}).json()
    assert 1 <= len(first) <= 4
    assert all(b["block_type"] == "section_bullets" for b in first)
    sections = client.get(f"/api/papers/{paper['id']}/sections").json()
    references_key = next(s["section_key"] for s in sections if s["title"] == "References")
    assert references_key not in {b["section_id"] for b in first}

    again = client.post(url, json={"language": "en"}).json()
    assert [b["id"] for b in again] == [b["id"] for b in first]
    picked = client.post(url, json={"language": "es", "section_keys": [sections[0]["section_key"]]}).json()
    assert [(b["section_id"], b["language"]) for b in picked] == [(sections[0]["section_key"], "es")]
    assert client.post(url, json={"section_keys": ["sec-99"]}).status_code == 404


def test_metadata_only_import_then_attach_pdf(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def crossref(doi: str) -> dict[str, Any]:
        return {
            "title": "A Curated Registry Title About Forecasting",
            "authors": ["Registry Author"],
            "year": 2020,
            "venue": "Journal of Tests",
            "abstract": "Registry abstract that must survive the placeholder PDF untouched.",
        }

    async def no_scholar(ref: str) -> None:
        return None

    monkeypatch.setattr(routes, "fetch_crossref", crossref)
    monkeypatch.setattr(routes, "fetch_semantic_scholar_paper", no_scholar)
    project_id = client.get("/api/projects").json()[0]["id"]
    paper = client.post(
        f"/api/projects/{project_id}/papers/import-identifier", json={"identifier": "10.1234/abcd.5678"}
    ).json()
    assert paper["tags"] == ["metadata-only"]
    assert paper["title"] == "A Curated Registry Title About Forecasting"
    assert paper["authors"] == ["Registry Author"]
    assert paper["abstract"].startswith("Registry abstract")
    assert paper["short_summary"].startswith("Registry abstract")
    assert client.get(f"/api/papers/{paper['id']}/references").json() == {"references": []}
    client.post(f"/api/papers/{paper['id']}/prepare-sections", json={})
    note = {"block_type": "user_note", "content": {"markdown": "mine"}}
    client.post(f"/api/papers/{paper['id']}/blocks", json=note)

    pdf = _journal_pdf(tmp_path / "journal.pdf")
    with open(pdf, "rb") as handle:
        response = client.post(
            f"/api/papers/{paper['id']}/attach-pdf",
            files={"file": ("real.pdf", handle, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["id"] == paper["id"]
    assert updated["tags"] == []
    assert updated["title"] == paper["title"] and updated["authors"] == ["Registry Author"]
    assert updated["venue"] == "Journal of Tests" and updated["doi"] == "10.1234/abcd.5678"
    assert updated["page_count"] == 2 and updated["is_indexed"] is True
    assert len(client.get(f"/api/papers/{paper['id']}/references").json()["references"]) == 2
    kinds = [b["block_type"] for b in client.get(f"/api/papers/{paper['id']}/blocks").json()]
    assert kinds == ["user_note"]
    assert paper["title"] in client.get(f"/api/projects/{project_id}/bib").text
    hits = client.post("/api/search", json={"query": "decouples load shapes", "paper_id": paper["id"]}).json()
    assert hits


def test_attach_pdf_replaces_junk_metadata_and_rejects_non_pdf(client: TestClient, tmp_path: Path) -> None:
    pdf = _journal_pdf(tmp_path / "journal.pdf")
    paper = _upload(client, pdf)
    client.patch(
        f"/api/papers/{paper['id']}",
        json={"title": "Paper Title (use style: paper title)", "authors": ["IEEE"], "doi": "10.3390/xxxxx"},
    )
    url = f"/api/papers/{paper['id']}/attach-pdf"
    bad = client.post(url, files={"file": ("x.pdf", b"not a pdf", "application/pdf")})
    assert bad.status_code == 400

    updated = client.post(
        url,
        files={"file": ("journal.pdf", pdf.read_bytes(), "application/pdf")},
        data={"resolve_remote": "false"},
    ).json()
    assert updated["title"] == TITLE
    assert updated["authors"][0] == "Ada Lovelace"
    assert updated["doi"] == ""


def test_chat_stream_offline_events(client: TestClient, tmp_path: Path) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    response = client.post("/api/chat/stream", json={"question": "What is decoupled?", "paper_id": paper["id"]})
    events = _events(response)
    names = [name for name, _ in events]
    assert names[:2] == ["user", "meta"] and names[-1] == "done" and "delta" in names
    assert events[1][1]["provider"] == "local" and events[1][1]["citations"]
    assert "".join(d["delta"] for n, d in events if n == "delta").strip() == events[-1][1]["content"]
    history = client.get(f"/api/papers/{paper['id']}/chat").json()
    assert [m["role"] for m in history] == ["user", "assistant"]
    missing = client.post("/api/chat/stream", json={"question": "Hi", "paper_id": "nope"})
    assert missing.status_code == 404


# ---------- Anthropic (mocked transport) ----------
def _mock_anthropic(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    real_client = httpx.AsyncClient

    def factory(*args: Any, **kwargs: Any) -> httpx.AsyncClient:
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", factory)


def _enable_anthropic(client: TestClient) -> None:
    client.patch("/api/settings", json={"providers": {"anthropic": {"enabled": True, "api_key": "test-key"}}})


def _sse_body(*events: dict[str, Any]) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def _message(text: str) -> httpx.Response:
    return httpx.Response(200, json={"content": [{"type": "text", "text": text}]})


def test_anthropic_streaming_has_no_temperature(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    _enable_anthropic(client)
    payloads: list[dict[str, Any]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payloads.append(json.loads(request.content))
        return httpx.Response(
            200,
            content=_sse_body(
                {"type": "message_start"},
                {"type": "content_block_delta", "delta": {"type": "thinking_delta", "thinking": "hmm"}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Load "}},
                {"type": "content_block_delta", "delta": {"type": "text_delta", "text": "shapes [Page 1]."}},
                {"type": "message_delta", "delta": {"stop_reason": "end_turn"}},
                {"type": "message_stop"},
            ),
        )

    _mock_anthropic(monkeypatch, handler)
    events = _events(client.post("/api/chat/stream", json={"question": "What?", "paper_id": paper["id"]}))
    assert [n for n, _ in events] == ["user", "meta", "delta", "delta", "done"]
    assert events[1][1]["model"] == "claude-sonnet-5-6"
    assert events[-1][1]["content"] == "Load shapes [Page 1]."
    assert payloads[0]["stream"] is True and "temperature" not in payloads[0]


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (httpx.Response(400, json={"error": {"message": "bad model"}}), "400: bad model"),
        (
            httpx.Response(200, content=_sse_body({"type": "message_delta", "delta": {"stop_reason": "refusal"}})),
            "declined",
        ),
        (
            httpx.Response(
                200,
                content=_sse_body({"type": "content_block_delta", "delta": {"type": "text_delta", "text": "Hal"}}),
            ),
            "ended before",
        ),
    ],
)
def test_chat_stream_errors(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, response: httpx.Response, expected: str
) -> None:
    _enable_anthropic(client)
    _mock_anthropic(monkeypatch, lambda request: response)
    events = _events(client.post("/api/chat/stream", json={"question": "Anything?"}))
    assert events[-1][0] == "error"
    assert expected in events[-1][1]["error"]
    assert "test-key" not in events[-1][1]["error"]
    assert "done" not in [n for n, _ in events]


def test_llm_metadata_and_questions(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _enable_anthropic(client)
    models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert "temperature" not in payload
        models.append(payload["model"])
        if "bibliographic metadata" in payload["system"]:
            return _message(
                json.dumps(
                    {
                        "title": "Paper Title (use style: paper title)",
                        "authors": ["Ada Lovelace", "Alan Turing"],
                        "venue": "ITISE",
                        "short_summary": "An LLM summary.",
                        "tags": ["Forecasting", "metadata-only"],
                    }
                )
            )
        return _message(json.dumps({"questions": ["Q one?", "Q two?", "Q three?"]}))

    _mock_anthropic(monkeypatch, handler)
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    assert paper["title"] == TITLE  # a placeholder from the model never wins
    assert paper["authors"] == ["Ada Lovelace", "Alan Turing"]
    assert paper["venue"] == "ITISE" and paper["short_summary"] == "An LLM summary."
    assert paper["tags"] == ["forecasting"]

    url = f"/api/papers/{paper['id']}/suggested-questions"
    assert client.get(url).json()["questions"] == ["Q one?", "Q two?", "Q three?"]
    calls = len(models)
    client.get(url)
    assert len(models) == calls  # cached
    assert set(models) == {"claude-haiku-5-5"}


def test_prepare_sections_does_not_cache_failed_generations(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    _enable_anthropic(client)
    _mock_anthropic(monkeypatch, lambda request: httpx.Response(529, json={"error": {"message": "busy"}}))
    assert client.post(f"/api/papers/{paper['id']}/prepare-sections", json={}).json() == []
    assert client.get(f"/api/papers/{paper['id']}/blocks").json() == []


# ---------- Context depth ----------
def _section(index: int, title: str, content: str, level: int = 1) -> PaperSectionOut:
    return PaperSectionOut(
        id=f"id-{index}",
        paper_id="p",
        section_key=f"sec-{index}",
        title=title,
        level=level,
        page_start=index,
        page_end=index,
        content=content,
        order_index=index,
    )


def _long_paper(filler: int) -> list[PaperSectionOut]:
    titles = [
        "Abstract",
        "1 Introduction",
        "2 Background",
        "3 Model Architecture",
        "4 Why Self-Attention",
        "5 Training",
        "6 Experiments",
        "7 Conclusion",
        "Acknowledgements",
        "References",
    ]
    return [
        _section(i, title, f"OPENING-{i}. " + "lorem ipsum " * filler + f" CLOSING-{i}.")
        for i, title in enumerate(titles, start=1)
    ]


def test_sections_digest_reaches_late_sections_and_skips_references() -> None:
    digest = _sections_digest(_long_paper(300))  # about 36k chars: fits whole
    assert len(digest) > 11000
    for i in range(1, 9):
        assert f"OPENING-{i}." in digest and f"CLOSING-{i}." in digest
    assert "References" not in digest and "Acknowledgements" not in digest
    assert "OPENING-10." not in digest


@pytest.mark.parametrize("max_chars", [64000, 11000, 2000])
def test_sections_digest_shares_the_budget_when_over(max_chars: int) -> None:
    digest = _sections_digest(_long_paper(3000), max_chars=max_chars)
    assert len(digest) <= max_chars
    assert digest.count("## ") == 8  # every body section survives
    assert "7 Conclusion" in digest and "References" not in digest
    if max_chars >= 11000:
        assert all(f"OPENING-{i}." in digest for i in range(1, 9))
        assert "CLOSING-7." in digest  # tail of the experiments, where tables sit
        chunks = {c.split(" (pp.")[0]: len(c) for c in digest.split("## ") if c}
        assert min(chunks.values()) >= 400
        assert chunks["6 Experiments"] > chunks["2 Background"]


def test_sections_digest_many_subsections_all_present() -> None:
    sections = [_section(i, f"3.{i} Part", "word " * 2000, level=2) for i in range(1, 61)]
    digest = _sections_digest(sections)
    assert len(digest) <= 64000 and digest.count("## ") == 60


def test_prompts_receive_the_whole_paper(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    sections = [s.model_dump() for s in _long_paper(300)]
    Repository(routes.get_db()).replace_sections(paper["id"], sections)
    _enable_anthropic(client)
    prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        # The paper travels as a cached system block, ahead of the task instructions.
        assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
        prompts.append(body["system"][0]["text"] + body["messages"][0]["content"])
        return _message(json.dumps({"overall_verdict": "ok"}))

    _mock_anthropic(monkeypatch, handler)
    assert client.post(f"/api/papers/{paper['id']}/reviewer2", json={}).status_code == 200
    assert "CLOSING-8." in prompts[0] and "OPENING-10." not in prompts[0]


# ---------- Settings ----------
def _stored_providers() -> dict[str, Any]:
    return Repository(routes.get_db()).get_all_settings()["providers"]


def test_api_keys_are_masked_and_survive_round_trips(client: TestClient) -> None:
    secret = "sk-test-0123456789WXYZ"
    patched = client.patch(
        "/api/settings", json={"providers": {"anthropic": {"enabled": True, "api_key": secret}}}
    )
    fetched = client.get("/api/settings")
    for response in (patched, fetched):
        assert secret not in response.text
        providers = response.json()["providers"]
        assert providers["anthropic"]["api_key"] == "••••••••WXYZ"
        assert providers["anthropic"]["has_api_key"] is True
        assert providers["ollama"]["has_api_key"] is False
    assert providers["openai"]["api_key"] == ""  # a partial patch keeps other providers

    client.patch("/api/settings", json={"providers": providers})  # masked value sent back
    assert _stored_providers()["anthropic"]["api_key"] == secret
    assert all("has_api_key" not in cfg for cfg in _stored_providers().values())

    client.patch("/api/settings", json={"providers": {"anthropic": {"enabled": False}}})  # omitted
    assert _stored_providers()["anthropic"]["api_key"] == secret

    cleared = client.patch("/api/settings", json={"providers": {"anthropic": {"api_key": ""}}}).json()
    assert cleared["providers"]["anthropic"]["has_api_key"] is False
    assert _stored_providers()["anthropic"]["api_key"] == ""
    assert client.patch("/api/settings", json={"providers": None}).status_code == 422


# ---------- Visualisation caching ----------
_VIZ = {
    "prerequisite-graph": {
        "nodes": [
            {"id": "p1", "label": "Sequence To Sequence Learning", "type": "paper"},
            {"id": "target", "label": "This paper", "type": "target"},
        ],
        "edges": [],
    },
    "table-chart": {"data": [{"method": "a", "score": 1}], "series": [{"key": "score"}]},
    "micro-sim": {"title": "Sim", "html_code": "<!doctype html><html></html>"},
}


@pytest.mark.parametrize("kind", list(_VIZ))
def test_visualizations_are_cached_until_forced(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    url = f"/api/papers/{paper['id']}/visualizations/{kind}"
    offline = client.post(url, json={}).json()
    assert offline["generated_by"] == "local-extractor"
    assert client.get(f"/api/papers/{paper['id']}/blocks").json() == []  # fallbacks are not cached

    _enable_anthropic(client)
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request.url.path)
        return _message(json.dumps(_VIZ[kind]))

    _mock_anthropic(monkeypatch, handler)
    first = client.post(url, json={}).json()
    assert first["generated_by"].startswith("anthropic:")
    assert client.post(url, json={}).json() == first and len(calls) == 1
    client.post(url, json={"force": True})
    assert len(calls) == 2

    if kind == "table-chart":
        client.post(url, json={"table_text": "| m | a |\n|---|---|\n| x | 1 |"})
        client.post(url, json={"table_text": "| m | a |\n|---|---|\n| x | 1 |"})
        assert len(calls) == 3  # its own cache entry
    if kind == "micro-sim":
        client.post(url, json={"topic": "Softmax"})
        client.post(url, json={"topic": "  softmax "})
        assert len(calls) == 3


def test_cached_prerequisite_graph_keeps_read_status_live(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    other = _upload(client, _ieee_pdf(tmp_path / "ieee.pdf"))
    client.patch(f"/api/papers/{other['id']}", json={"title": "Sequence To Sequence Learning"})
    _enable_anthropic(client)
    _mock_anthropic(monkeypatch, lambda request: _message(json.dumps(_VIZ["prerequisite-graph"])))
    url = f"/api/papers/{paper['id']}/visualizations/prerequisite-graph"

    node = client.post(url, json={}).json()["nodes"][0]
    assert node["local_paper_id"] == other["id"] and node["is_read"] is False
    client.patch(f"/api/papers/{other['id']}", json={"status": "read"})
    assert client.post(url, json={}).json()["nodes"][0]["is_read"] is True
    client.delete(f"/api/papers/{other['id']}")
    assert client.post(url, json={}).json()["nodes"][0]["in_workspace"] is False


# ---------- attach-pdf ----------
@pytest.mark.parametrize(
    "junk",
    [
        f"{TITLE} Authors: Ada Lovelace DOI: 10.3390/engproc.1",
        "Imported metadata reference. Attach full PDF to inspect complete figures and tables.",
        "",
    ],
)
def test_attach_pdf_regenerates_placeholder_summary(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, junk: str
) -> None:
    pdf = _journal_pdf(tmp_path / "journal.pdf")
    paper = _upload(client, pdf)
    client.patch(f"/api/papers/{paper['id']}", json={"short_summary": junk, "tags": []})
    _enable_anthropic(client)
    meta = {"short_summary": "A fresh model summary.", "tags": ["forecasting"]}
    _mock_anthropic(monkeypatch, lambda request: _message(json.dumps(meta)))
    updated = client.post(
        f"/api/papers/{paper['id']}/attach-pdf",
        files={"file": ("journal.pdf", pdf.read_bytes(), "application/pdf")},
        data={"resolve_remote": "false"},
    ).json()
    assert updated["short_summary"] == "A fresh model summary."
    assert updated["tags"] == ["forecasting"]


# ---------- Extracted text ----------
@pytest.mark.parametrize(
    ("raw", "clean"),
    [
        ("H<sub>2</sub>O and x<sup>a</sup><br>next<br/>line", "H2O and xa next line"),
        ("dimension _dk_ , matrix _Q_ . _d_model", "dimension dk , matrix Q . d_model"),
        ("R<sup>2</sup> of _n_<sup>2</sup>, 10<sup>19</sup>", "R^2 of n^2, 10^19"),
        ("Mateo<sup>1</sup> costs 2_.3·_ 10<sup>19</sup>", "Mateo1 costs 2.3· 10^19"),
        ("keep W_Q, is_normal, <pad> and __init__", "keep W_Q, is_normal, <pad> and __init__"),
        ("$x_{i} <br> _a_$ and `_private_`", "$x_{i} <br> _a_$ and `_private_`"),
        ("$$\\sum_{i} q_i$$ https://x.org/_a_", "$$\\sum_{i} q_i$$ https://x.org/_a_"),
        ("| _a_ | b<br>c |\n|---|---|", "| a | b c |\n|---|---|"),
    ],
)
def test_clean_extracted_text(raw: str, clean: str) -> None:
    assert clean_extracted_text(raw) == clean
    assert clean_extracted_text(clean) == clean


def test_search_hits_are_clean_for_new_and_old_rows(client: TestClient, tmp_path: Path) -> None:
    chunk = chunk_paper_sections(
        paper_id="p",
        paper_title="T",
        year=None,
        sections=[{"title": "A", "content": "the _dk_<sup>a</sup> size"}],
    )[0]
    assert chunk.content == "the dka size"
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    with routes.get_db().connection() as conn:  # a row indexed before the cleaning existed
        conn.execute("UPDATE chunks SET content = content || ' <sup>9</sup><br>'")
    hits = client.post("/api/search", json={"query": "load shapes", "paper_id": paper["id"]}).json()
    assert hits and all("<" not in h["content"] + h["window_context"] for h in hits)


# ---------- Chat ----------
def test_offline_answer_has_no_internal_jargon(client: TestClient, tmp_path: Path) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    hits = client.post("/api/search", json={"query": "load shapes", "paper_id": paper["id"]}).json()
    models = [routes.SearchHit(**h) for h in hits]
    for lang, opening in (("en", "Matching passages from your library"), ("es", "Pasajes relevantes")):
        answer = local_rag_answer("load shapes", models, lang)
        assert opening in answer
        for jargon in ("sqlite-vec", "FTS5", "RRF", "Hybrid RAG"):
            assert jargon not in answer


def _history(client: TestClient, paper_id: str) -> list[tuple[str, str]]:
    return [(m["role"], m["content"]) for m in client.get(f"/api/papers/{paper_id}/chat").json()]


async def _stop_stream(paper_id: str, frames: int, error: type[BaseException] | None) -> None:
    db = routes.get_db()
    repo = Repository(db)
    response = await routes.chat_qa_stream(
        ChatRequest(question="What is decoupled?", paper_id=paper_id),
        repo,
        HybridRAGEngine(db, repo),
    )
    stream = response.body_iterator
    for _ in range(frames):
        await anext(stream)
    if error:
        with pytest.raises(error):
            await stream.athrow(error())
    else:
        await stream.aclose()


@pytest.mark.parametrize("error", [None, asyncio.CancelledError])
def test_stopped_stream_keeps_partial_answer(
    client: TestClient, tmp_path: Path, error: type[BaseException] | None
) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    asyncio.run(_stop_stream(paper["id"], 4, error))  # user, meta, two deltas
    history = client.get(f"/api/papers/{paper['id']}/chat").json()
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert history[1]["content"] == "**Matching passages" and history[1]["citations"]


def test_stream_stopped_before_any_text_saves_no_answer(client: TestClient, tmp_path: Path) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    asyncio.run(_stop_stream(paper["id"], 2, None))
    assert [role for role, _ in _history(client, paper["id"])] == ["user"]


def test_partial_endpoint_and_disconnect_store_one_answer(
    client: TestClient, tmp_path: Path
) -> None:
    paper = _upload(client, _journal_pdf(tmp_path / "journal.pdf"))
    url = f"/api/papers/{paper['id']}/chat/partial"

    # Disconnect first, then the client reports the shorter prefix it actually showed.
    asyncio.run(_stop_stream(paper["id"], 5, None))
    saved = client.post(url, json={"content": "**Matching"})
    assert saved.status_code == 200, saved.text
    assert [m for m in _history(client, paper["id"]) if m[0] == "assistant"] == [
        ("assistant", "**Matching")
    ]

    # Client first, then the server notices the disconnect.
    client.delete(f"/api/papers/{paper['id']}/chat")
    repo = Repository(routes.get_db())
    for role, content in (("user", "q"), ("assistant", "**Matching")):
        repo.add_chat_message(
            paper_id=paper["id"],
            project_id=paper["project_id"],
            scope="full_paper",
            scope_ref="",
            role=role,
            content=content,
        )
    routes._save_partial(
        repo,
        paper_id=paper["id"],
        project_id=paper["project_id"],
        scope="full_paper",
        scope_ref="",
        content="**Matching passages ",
        citations=[],
        replace=False,
    )
    assert _history(client, paper["id"]) == [("user", "q"), ("assistant", "**Matching")]
    assert client.post(url, json={"content": "   "}).status_code == 422
    assert client.post("/api/papers/nope/chat/partial", json={"content": "x"}).status_code == 404


# ---------- Providers ----------
def test_long_prompts_fit_cli_and_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    class Proc:
        returncode = 0

        async def communicate(self, data: bytes | None = None) -> tuple[bytes, bytes]:
            seen["stdin"] = data
            return b"answer", b""

    async def spawn(*args: str, **kwargs: Any) -> Proc:
        seen["args"] = args
        return Proc()

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr("shutil.which", lambda cmd: cmd)
    router = LLMRouter({"providers": {"cli_claude": {"enabled": True}}})
    response = asyncio.run(router.complete(system="s", prompt="x" * 64000))
    assert response and response.text == "answer"
    assert len(seen["args"][2]) < 200 and len(seen["stdin"]) > 64000

    _, payload = LLMRouter._ollama_request({}, "m", "s", "x" * 64000, None, 0.2)
    assert payload["options"]["num_ctx"] > 16000
    _, short = LLMRouter._ollama_request({}, "m", "s", "hi", None, 0.2)
    assert "num_ctx" not in short["options"]
