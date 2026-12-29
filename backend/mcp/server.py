"""
Folia Local MCP Server (Interoperability Layer).

Exposes workspace tools for Google Antigravity, Claude Desktop, or Cursor:
  - list_projects
  - list_papers
  - search_papers
  - get_paper_section
  - pin_block_to_living_paper
"""

from __future__ import annotations

from typing import Any

try:
    from mcp.server.mcpserver import MCPServer as _MCPServer
except ImportError:  # pragma: no cover - mcp v1 compatibility
    from mcp.server.fastmcp import FastMCP as _MCPServer  # type: ignore[no-redef]

from backend.db.database import get_db
from backend.db.models import LivingBlockCreate
from backend.db.repositories import Repository
from backend.rag.engine import HybridRAGEngine

mcp = _MCPServer("folia-local")


def _services() -> tuple[Repository, HybridRAGEngine]:
    db = get_db()
    repo = Repository(db)
    rag = HybridRAGEngine(db, repo)
    return repo, rag


@mcp.tool()
def list_projects() -> list[dict[str, Any]]:
    """List all local Folia research projects."""
    repo, _ = _services()
    return [p.model_dump() for p in repo.list_projects()]


@mcp.tool()
def list_papers(project_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
    """List research papers in the local Folia workspace, optionally filtered by project or status."""
    repo, _ = _services()
    return [p.model_dump() for p in repo.list_papers(project_id=project_id, status=status)]


@mcp.tool()
async def search_papers(
    query: str,
    project_id: str | None = None,
    paper_id: str | None = None,
    top_k: int = 6,
) -> list[dict[str, Any]]:
    """Run Hybrid RAG search (sqlite-vec + FTS5 BM25 + RRF) across local papers."""
    _, rag = _services()
    hits = await rag.hybrid_search(
        query=query,
        project_id=project_id,
        paper_id=paper_id,
        top_k=top_k,
        expand_window=True,
    )
    return [h.model_dump() for h in hits]


@mcp.tool()
def get_paper_section(paper_id: str, section_key: str | None = None) -> dict[str, Any]:
    """Retrieve parsed sections (or a specific section by key) for a paper in Folia."""
    repo, _ = _services()
    paper = repo.get_paper(paper_id)
    if not paper:
        return {"error": f"Paper '{paper_id}' not found"}
    if section_key:
        sec = repo.get_section(paper_id, section_key)
        if not sec:
            return {"error": f"Section '{section_key}' not found"}
        return {"paper_title": paper.title, "section": sec.model_dump()}
    sections = repo.list_sections(paper_id)
    return {
        "paper_title": paper.title,
        "sections": [
            {
                "section_key": s.section_key,
                "title": s.title,
                "page_start": s.page_start,
                "page_end": s.page_end,
            }
            for s in sections
        ],
    }


@mcp.tool()
def pin_block_to_living_paper(
    paper_id: str,
    title: str,
    markdown_content: str,
    section_id: str = "",
    block_type: str = "pinned_qa",
    language: str = "en",
) -> dict[str, Any]:
    """Permanently embed a note, answer, or summary block into a paper's Living Paper view."""
    repo, _ = _services()
    paper = repo.get_paper(paper_id)
    if not paper:
        return {"error": f"Paper '{paper_id}' not found"}
    content = (
        {"question": title, "answer": markdown_content, "citations": []}
        if block_type == "pinned_qa"
        else {"title": title, "markdown": markdown_content}
    )
    blk = repo.create_living_block(
        paper_id,
        LivingBlockCreate(
            section_id=section_id,
            block_type=block_type,
            language=language,
            content=content,
        ),
    )
    return blk.model_dump()


if __name__ == "__main__":
    mcp.run()
