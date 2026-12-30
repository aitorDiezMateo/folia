from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.db.database import Database, set_db
from backend.ingestion.chunker import chunk_paper_sections
from backend.main import create_app
from backend.mcp.server import (
    get_paper_section,
    list_papers,
    list_projects,
    pin_block_to_living_paper,
    search_papers,
)


def _build_sample_pdf(path: Path, title: str, body_sections: list[tuple[str, str]]) -> Path:
    doc = pymupdf.open()
    for idx, (heading, body) in enumerate(body_sections):
        page = doc.new_page()
        prefix = f"{title}\n\n" if idx == 0 else ""
        text = f"{prefix}{heading}\n\n{body}"
        page.insert_textbox(pymupdf.Rect(50, 50, page.rect.width - 50, page.rect.height - 50), text, fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    db = Database(tmp_path / "test_folia.db")
    set_db(db)
    app = create_app()
    with TestClient(app) as c:
        yield c


def test_atomic_chunking_preserves_equations_and_tables() -> None:
    sections = [
        {
            "title": "3. Methodology",
            "page_start": 3,
            "page_end": 4,
            "content": (
                "We introduce scaled dot-product attention for sequence modeling.\n\n"
                "$$\\text{Attention}(Q,K,V) = \\text{softmax}\\left(\\frac{QK^T}{\\sqrt{d_k}}\\right)V$$\n\n"
                "| Model | BLEU | Latency |\n"
                "| --- | --- | --- |\n"
                "| RNN | 24.1 | 42ms |\n"
                "| Transformer | 28.4 | 11ms |\n\n"
                "Finally we evaluate across WMT benchmarks."
            ),
        }
    ]
    chunks = chunk_paper_sections(
        paper_id="p-1",
        paper_title="Attention Is All You Need",
        year=2017,
        sections=sections,
    )
    types = [c.chunk_type for c in chunks]
    assert "equation" in types
    assert "table" in types
    assert "text" in types
    for c in chunks:
        assert c.embedded_text.startswith("[Paper: Attention Is All You Need (2017) | Sec: 3. Methodology]")
    eq_chunk = next(c for c in chunks if c.chunk_type == "equation")
    assert "\\text{softmax}" in eq_chunk.content
    tbl_chunk = next(c for c in chunks if c.chunk_type == "table")
    assert "Transformer | 28.4" in tbl_chunk.content


def test_full_end_to_end_workspace_flow(client: TestClient, tmp_path: Path) -> None:
    # 1. Health & default project
    health = client.get("/api/health").json()
    assert health["status"] == "ok"

    projects = client.get("/api/projects").json()
    assert len(projects) == 1
    proj_id = projects[0]["id"]

    # Create a second independent project
    p2 = client.post("/api/projects", json={"name": "Multi-Agent Systems", "description": "LLM agents"}).json()
    assert p2["name"] == "Multi-Agent Systems"

    # 2. Upload two real PDFs (offline remote resolution disabled for deterministic speed)
    pdf1 = _build_sample_pdf(
        tmp_path / "transformers.pdf",
        "Sparse Attention Transformers for Long Sequences",
        [
            (
                "Abstract",
                "We propose Sparse Attention Transformers (SAT) to reduce quadratic memory complexity in long sequence modeling. "
                "Experiments show 3.2x faster inference with higher accuracy on long-context benchmarks.",
            ),
            (
                "1. Introduction",
                "Standard self-attention scales quadratically with sequence length L. Our goal is to preserve global context using block-sparse routing.",
            ),
            (
                "2. Methodology",
                "The attention weights use temperature tau and scaled dot products. See Reference [1] for baseline scaling laws.",
            ),
            (
                "References",
                "[1] Vaswani et al. Attention Is All You Need. NeurIPS 2017.",
            ),
        ],
    )
    pdf2 = _build_sample_pdf(
        tmp_path / "rlhf.pdf",
        "Direct Preference Optimization for Aligned Agents",
        [
            (
                "Abstract",
                "Direct Preference Optimization (DPO) replaces reinforcement learning reward models with a closed-form classification objective.",
            ),
            (
                "1. Results",
                "DPO outperforms PPO on helpfulness and safety benchmarks with lower variance and simpler training.",
            ),
        ],
    )

    with open(pdf1, "rb") as f1:
        r1 = client.post(
            f"/api/projects/{proj_id}/papers/upload",
            files={"file": ("transformers.pdf", f1, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    assert r1.status_code == 200
    paper1 = r1.json()
    assert paper1["is_indexed"] is True
    assert paper1["page_count"] == 4
    assert paper1["short_summary"]

    with open(pdf2, "rb") as f2:
        r2 = client.post(
            f"/api/projects/{proj_id}/papers/upload",
            files={"file": ("rlhf.pdf", f2, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    assert r2.status_code == 200
    paper2 = r2.json()
    assert paper2["is_indexed"] is True

    # 3. Verify auto-synced BibTeX
    bib_resp = client.get(f"/api/projects/{proj_id}/bib")
    assert bib_resp.status_code == 200
    assert "@" in bib_resp.text
    assert paper1["title"] in bib_resp.text

    # 4. Update quick_notes and reading status
    patched = client.patch(
        f"/api/papers/{paper1['id']}",
        json={"status": "reading", "quick_notes": "Strong baseline for Section 3"},
    ).json()
    assert patched["status"] == "reading"
    assert patched["quick_notes"] == "Strong baseline for Section 3"

    # 5. Hybrid RAG search
    hits = client.post(
        "/api/search",
        json={"query": "quadratic memory complexity sparse attention", "project_id": proj_id, "top_k": 5},
    ).json()
    assert len(hits) >= 1
    assert hits[0]["paper_id"] == paper1["id"]
    assert hits[0]["window_context"]

    # 6. Auto-group by topic
    groups = client.post(f"/api/projects/{proj_id}/auto-group").json()
    assert len(groups) >= 1
    assert all(g["is_ai_generated"] for g in groups)

    # 7. Living Paper: Pre-Reading + Easy Read (bilingual EN/ES cached)
    pre_en = client.post(f"/api/papers/{paper1['id']}/pre-reading", json={"language": "en"}).json()
    assert "plain_language_brief" in pre_en["content"]
    assert "prerequisites" in pre_en["content"]
    assert "novelty_delta" in pre_en["content"]

    pre_en_cached = client.post(f"/api/papers/{paper1['id']}/pre-reading", json={"language": "en"}).json()
    assert pre_en_cached["id"] == pre_en["id"]

    sections = client.get(f"/api/papers/{paper1['id']}/sections").json()
    assert len(sections) >= 1
    easy_es = client.post(
        f"/api/papers/{paper1['id']}/sections/{sections[0]['section_key']}/easy-read",
        json={"language": "es", "preserve_english_terms": True},
    ).json()
    assert easy_es["language"] == "es"
    assert len(easy_es["content"]["level1_bullets"]) >= 1

    # 8. Chat Q&A + Pin to Living Paper
    chat_res = client.post(
        "/api/chat",
        json={
            "question": "How does SAT reduce memory complexity?",
            "paper_id": paper1["id"],
            "scope": "full_paper",
        },
    ).json()
    assert chat_res["assistant_message"]["citations"]
    pinned = client.post(
        f"/api/papers/{paper1['id']}/pin-qa",
        json={
            "question": "How does SAT reduce memory complexity?",
            "answer": chat_res["assistant_message"]["content"],
            "section_id": sections[0]["section_key"],
            "citations": chat_res["assistant_message"]["citations"],
            "language": "en",
        },
    ).json()
    assert pinned["block_type"] == "pinned_qa"

    # 9. Visualizations, Equation Breakdown, Reviewer 2, Notation Glossary, Skimming Layers, SOTA Matrix
    flow = client.post(f"/api/papers/{paper1['id']}/visualizations/architecture-flow", json={}).json()
    assert len(flow["nodes"]) >= 3 and len(flow["steps"]) >= 3

    trace = client.post(f"/api/papers/{paper1['id']}/visualizations/algorithm-trace", json={}).json()
    assert len(trace["iterations"]) >= 3

    pgraph = client.post(f"/api/papers/{paper1['id']}/visualizations/prerequisite-graph", json={}).json()
    assert any(n["id"] == "target" for n in pgraph["nodes"])

    chart = client.post(
        f"/api/papers/{paper1['id']}/visualizations/table-chart",
        json={"table_text": "| Model | Acc |\n|---|---|\n| Base | 70 |\n| SAT | 85 |"},
    ).json()
    assert len(chart["data"]) == 2

    sim = client.post(f"/api/papers/{paper1['id']}/visualizations/micro-sim", json={"topic": "Softmax"}).json()
    assert "<html" in sim["html_code"].lower()

    eq = client.post(
        f"/api/papers/{paper1['id']}/equation-breakdown",
        json={"equation_text": "y = softmax(QK^T / sqrt(d_k))V", "pin": True},
    ).json()
    assert "pytorch_code" in eq["result"]
    assert eq["pinned_block"] is not None

    audit = client.post(f"/api/papers/{paper1['id']}/reviewer2", json={}).json()
    assert audit["overall_verdict"]

    glossary = client.post(f"/api/papers/{paper1['id']}/notation-glossary", json={}).json()
    assert "entries" in glossary

    skimming = client.post(f"/api/papers/{paper1['id']}/skimming-layers", json={}).json()
    assert set(skimming.keys()) >= {"objective", "methodology", "results", "limitations"}

    sota = client.post(f"/api/projects/{proj_id}/sota-matrix", json={}).json()
    assert "\\begin{tabular}" in sota["latex_table"]
    assert "|" in sota["markdown_table"]

    # 10. Highlights & PDF serving
    hl = client.post(
        f"/api/papers/{paper1['id']}/highlights",
        json={"page_number": 1, "color": "#FACC15", "text": "Sparse Attention Transformers", "note": "Key term"},
    ).json()
    assert hl["text"] == "Sparse Attention Transformers"
    pdf_resp = client.get(f"/api/papers/{paper1['id']}/pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"] == "application/pdf"

    # 11. Verify MCP Server tools directly against the same local DB
    assert len(list_projects()["projects"]) == 2
    assert list_papers(project_id=proj_id)["total"] == 2
    sec_info = get_paper_section(paper1["id"])
    assert sec_info["title"] == paper1["title"]
    mcp_pinned = pin_block_to_living_paper(paper1["id"], "MCP Note", "Pinned via MCP tool")
    assert mcp_pinned["block_type"] == "pinned_qa"


@pytest.mark.asyncio
async def test_mcp_search_tool(client: TestClient, tmp_path: Path) -> None:
    proj_id = client.get("/api/projects").json()[0]["id"]
    pdf = _build_sample_pdf(
        tmp_path / "mcp_test.pdf",
        "Quantum Error Correction Codes",
        [("Abstract", "Surface codes achieve fault tolerant quantum computation with low logical error rates.")],
    )
    with open(pdf, "rb") as f:
        client.post(
            f"/api/projects/{proj_id}/papers/upload",
            files={"file": ("mcp_test.pdf", f, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    results = (await search_papers("surface codes quantum"))["passages"]
    assert len(results) >= 1
    assert "Quantum" in results[0]["paper_title"]
