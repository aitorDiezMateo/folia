from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import re
import shutil
import threading
import time
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any, Literal

import pymupdf
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, PlainTextResponse, Response
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from backend import __version__
from backend.agent.auth import AgentActionError, current_principal, make_agent_router
from backend.config import settings
from backend.db.database import Database, get_db
from backend.db.models import (
    ChatMessageOut,
    ChatRequest,
    CitationChip,
    HighlightCreate,
    HighlightOut,
    HighlightUpdate,
    LivingBlockCreate,
    LivingBlockOut,
    LivingBlockUpdate,
    PaperOut,
    PaperSectionOut,
    PaperUpdate,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    SearchHit,
    SearchRequest,
    StudioArtifactOut,
    TopicGroupCreate,
    TopicGroupOut,
    TopicGroupUpdate,
)
from backend.db.repositories import Repository
from backend.discover.clients import lookup_unpaywall_pdfs
from backend.discover.service import (
    explore_graph as discover_explore_graph,
)
from backend.discover.service import (
    import_discover_candidate as discover_import_candidate,
)
from backend.discover.service import (
    recommend_for_project as discover_recommend_for_project,
)
from backend.discover.service import (
    search_papers as discover_search_papers,
)
from backend.ingestion.figures import extract_paper_figures
from backend.ingestion.metadata import (
    build_csl_json,
    download_pdf,
    fetch_arxiv,
    fetch_crossref,
    fetch_semantic_scholar_paper,
    generate_bibtex,
    lookup_citation_info,
    resolve_metadata,
    sync_project_bib,
)
from backend.ingestion.parser import (
    ParsedDocument,
    clean_extracted_text,
    extract_references,
    is_placeholder_doi,
    is_placeholder_title,
    parse_pdf,
)
from backend.llm.generators import (
    answer_rag_question,
    build_rag_prompt,
    canonical_paper_context,
    enrich_prerequisite_graph,
    extract_paper_metadata_with_llm,
    generate_algorithm_trace,
    generate_architecture_flow,
    generate_equation_breakdown,
    generate_figure_explanations,
    generate_micro_simulation,
    generate_multi_paper_artifact,
    generate_notation_glossary,
    generate_pre_reading,
    generate_prerequisite_deep_dive,
    generate_prerequisite_graph,
    generate_reviewer2_audit,
    generate_scoped_artifact,
    generate_section_easy_read,
    generate_sections_easy_read_batch,
    generate_short_summary,
    generate_skimming_layers,
    generate_sota_matrix,
    generate_suggested_questions,
    generate_table_chart,
    generate_table_figure_explanation,
    generate_visual_plan,
    local_rag_answer,
    multi_paper_context,
    multi_paper_digest,
    refine_studio_artifact,
    synthesize_discover_results,
    translate_cached_block,
)
from backend.llm.providers import LLMError, LLMRouter, fetch_provider_models
from backend.mcp import clients as mcp_clients
from backend.rag.engine import HybridRAGEngine
from backend.rag.indexer import index_status
from backend.rag.local_models import MODELS, downloader

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api")

METADATA_ONLY_TAG = "metadata-only"
_PLACEHOLDER_NOTE = "Imported metadata reference. Attach full PDF to inspect complete figures and tables."
# Blocks derived from the PDF text; stale once the PDF is replaced. User notes and pins survive.
_GENERATED_BLOCKS = (
    "pre_reading",
    "section_bullets",
    "notation_glossary",
    "skimming_layers",
    "reviewer2",
    "diagram_reactflow",
    "algorithm_trace",
    "prerequisite_graph",
    "suggested_questions",
    "table_chart",
    "micro_sim",
    "visual_plan",
    "paper_figures",
    "figure_explanations",
)
_KEY_MASK = "••••••••"


def get_repo(db: Database = Depends(get_db)) -> Repository:
    return Repository(db)


def get_rag(db: Database = Depends(get_db)) -> HybridRAGEngine:
    return HybridRAGEngine(db, Repository(db))


def _make_router(repo: Repository, paper_id: str = "", operation: str = "") -> LLMRouter:
    """A router that writes every call to the usage ledger."""
    principal = current_principal()
    if principal is not None and principal.actor_type == "agent":
        return make_agent_router(repo, paper_id, operation)  # an agent's spending limits apply
    return LLMRouter(
        repo.get_all_settings(),
        usage_recorder=repo.record_llm_usage,
        rate_limit_recorder=repo.upsert_provider_rate_limits,
        default_paper_id=paper_id,
        default_operation=operation,
    )


async def _translated(
    repo: Repository,
    llm_router: LLMRouter,
    paper_id: str,
    block_type: str,
    lang: str,
    section_id: str,
    preserve_en: bool,
) -> dict[str, Any] | None:
    """The block translated from the other language, when a model already generated it there."""
    other = "en" if lang == "es" else "es"
    source = repo.find_cached_block(paper_id, block_type, other, section_id=section_id)
    if not source or _is_local_output(source.content):
        return None
    return await translate_cached_block(
        llm_router,
        block_type=block_type,
        content=source.content,
        target_language=lang,
        preserve_english=preserve_en,
    )


def _resolve_lang(repo: Repository, paper: PaperOut | None = None, explicit: str | None = None) -> tuple[str, bool]:
    cfg = repo.get_all_settings()
    lang = explicit or (paper.ai_language_override if paper and paper.ai_language_override else "") or cfg.get("ai_language") or "en"
    preserve_en = bool(cfg.get("preserve_english_terms", True))
    return ("es" if str(lang).startswith("es") else "en"), preserve_en


def _figures_dir(repo: Repository, paper_id: str) -> Path:
    """``settings.papers_dir / "<id>_figures"``, resolved from the active database."""
    return repo.db.db_path.parent / "papers" / f"{paper_id}_figures"


def _sync_bib_for_project(repo: Repository, project_id: str) -> None:
    project = repo.get_project(project_id)
    if not project:
        return
    papers = repo.list_papers(project_id=project_id)
    sync_project_bib(project, papers)


def _create_fallback_pdf(target_path: Path, title: str, authors: list[str], abstract: str, extra: str = "") -> None:
    doc = pymupdf.open()
    page = doc.new_page()
    author_line = ", ".join(authors) if authors else "Unknown Authors"
    rect = pymupdf.Rect(54, 54, page.rect.width - 54, page.rect.height - 54)
    # insert_textbox writes nothing when the text overflows, so shrink until it fits.
    for size, limit in ((11, 6000), (9, 6000), (9, 2500), (9, 600)):
        body = (
            f"{title}\n\n"
            f"Authors: {author_line}\n"
            f"{extra}\n\n"
            f"Abstract\n\n"
            f"{abstract[:limit] or _PLACEHOLDER_NOTE}\n"
        )
        if page.insert_textbox(rect, body, fontsize=size, fontname="helv") >= 0:
            break
    doc.save(str(target_path))
    doc.close()


def _papers_dir(repo: Repository, project_id: str) -> Path:
    path = repo.db.db_path.parent / "papers" / project_id
    path.mkdir(parents=True, exist_ok=True)
    return path


async def _save_upload(repo: Repository, project_id: str, paper_id: str, file: UploadFile) -> tuple[Path, ParsedDocument]:
    """Stores an uploaded PDF and parses it; a file that is not a readable PDF is rejected."""
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Empty PDF file")

    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", file.filename or f"{paper_id}.pdf")[-120:]
    if not safe_name.lower().endswith(".pdf"):
        safe_name += ".pdf"
    dest_path = _papers_dir(repo, project_id) / f"{paper_id[:8]}_{uuid.uuid4().hex[:6]}_{safe_name}"
    dest_path.write_bytes(raw_bytes)
    try:
        if b"%PDF" not in raw_bytes[:1024]:
            raise ValueError("missing PDF header")
        parsed = await asyncio.to_thread(parse_pdf, dest_path)
    except Exception as exc:
        dest_path.unlink(missing_ok=True)
        logger.warning("Rejected unreadable PDF upload: %s", exc)
        raise HTTPException(status_code=400, detail="The file could not be read as a PDF") from exc
    return dest_path, parsed


async def _extract_metadata(
    llm_router: LLMRouter,
    parsed: ParsedDocument,
    filename: str,
    lang: str,
    *,
    resolve_remote: bool,
    doi: str = "",
    arxiv_id: str = "",
) -> tuple[dict[str, Any], str, list[str]]:
    """Parser heuristics, refined by the LLM when configured, then by CrossRef/arXiv."""
    page1 = parsed.pages[0].text if parsed.pages else ""
    llm = await extract_paper_metadata_with_llm(llm_router, page1, filename, parsed, lang) or {}

    # A long parsed abstract is verbatim; only fall back to the LLM's copy when it is missing.
    abstract = parsed.abstract if len(parsed.abstract) >= 200 else llm.get("abstract") or parsed.abstract
    year = parsed.year if parsed.arxiv_id else llm.get("year") or parsed.year
    meta = await resolve_metadata(
        title=llm.get("title") or parsed.title,
        authors=llm.get("authors") or parsed.authors,
        year=year,
        doi=parsed.doi or doi,
        arxiv_id=parsed.arxiv_id or arxiv_id,
        abstract=abstract,
        venue=llm.get("venue", ""),
        enable_remote=resolve_remote,
    )
    summary = llm.get("short_summary") or await generate_short_summary(
        llm_router,
        title=meta["title"],
        abstract=meta["abstract"],
        markdown=parsed.full_markdown,
        language=lang,
    )
    return meta, summary, llm.get("tags", [])


async def _index_paper(
    repo: Repository,
    rag: HybridRAGEngine,
    paper: PaperOut,
    sections: list[dict[str, Any]],
    references: list[dict[str, Any]],
) -> PaperOut:
    repo.replace_sections(paper.id, sections)
    repo.set_references(paper.id, references)
    await rag.index_paper(paper, sections)
    _sync_bib_for_project(repo, paper.project_id)
    updated = repo.get_paper(paper.id)
    assert updated is not None
    return updated


async def _references_for(repo: Repository, paper: PaperOut) -> list[dict[str, Any]]:
    """Stored references, extracted on demand for papers ingested before they were persisted."""
    stored = repo.get_references(paper.id)
    if stored is not None:
        return stored
    pdf_path = Path(paper.file_path)
    if METADATA_ONLY_TAG in paper.tags or not pdf_path.exists():
        return []
    try:
        references = await asyncio.to_thread(extract_references, pdf_path)
    except Exception as exc:
        logger.warning("Reference extraction failed for %s: %s", paper.id, exc)
        return []
    repo.set_references(paper.id, references)
    return references


# ---------- Health ----------
@router.get("/health")
async def health(db: Database = Depends(get_db)) -> dict[str, Any]:
    return {
        "status": "ok",
        "version": __version__,
        "db_path": str(db.db_path),
    }


# ---------- Projects ----------
@router.get("/projects", response_model=list[ProjectOut])
async def list_projects(repo: Repository = Depends(get_repo)) -> list[ProjectOut]:
    return repo.list_projects()


@router.post("/projects", response_model=ProjectOut)
async def create_project(payload: ProjectCreate, repo: Repository = Depends(get_repo)) -> ProjectOut:
    proj = repo.create_project(payload)
    _sync_bib_for_project(repo, proj.id)
    return proj


@router.patch("/projects/{project_id}", response_model=ProjectOut)
async def update_project(
    project_id: str, payload: ProjectUpdate, repo: Repository = Depends(get_repo)
) -> ProjectOut:
    proj = repo.update_project(project_id, payload)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    _sync_bib_for_project(repo, proj.id)
    return proj


@router.delete("/projects/{project_id}")
async def delete_project(project_id: str, repo: Repository = Depends(get_repo)) -> dict[str, bool]:
    project = repo.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    papers = repo.list_papers(project_id=project_id)
    ok = repo.delete_project(project_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Project not found")

    data_root = repo.db.db_path.parent
    for paper in papers:
        shutil.rmtree(_figures_dir(repo, paper.id), ignore_errors=True)
        if paper.file_path:
            try:
                Path(paper.file_path).unlink(missing_ok=True)
            except OSError:
                pass
    shutil.rmtree(data_root / "papers" / project_id, ignore_errors=True)

    # Remove only Folia-managed .bib files inside <data_dir>/bib; never delete user-specified paths.
    if project.bib_export_path:
        managed_bib_dir = (data_root / "bib").resolve()
        bib_path = Path(project.bib_export_path).resolve()
        if bib_path.is_relative_to(managed_bib_dir):
            try:
                bib_path.unlink(missing_ok=True)
            except OSError:
                pass
    return {"deleted": True}


@router.get("/projects/{project_id}/bib", response_class=PlainTextResponse)
async def export_project_bib(project_id: str, repo: Repository = Depends(get_repo)) -> str:
    project = repo.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    papers = repo.list_papers(project_id=project_id)
    return sync_project_bib(project, papers)


class SotaMatrixRequest(BaseModel):
    paper_ids: list[str] = Field(default_factory=list)
    group_id: str | None = None
    language: str | None = None


@router.post("/projects/{project_id}/sota-matrix")
async def project_sota_matrix(
    project_id: str, payload: SotaMatrixRequest, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    if payload.group_id:
        papers = repo.list_papers(project_id=project_id, group_id=payload.group_id)
    else:
        papers = repo.list_papers(project_id=project_id)
    if payload.paper_ids:
        wanted = set(payload.paper_ids)
        papers = [p for p in papers if p.id in wanted]
    if not papers:
        raise HTTPException(status_code=400, detail="No papers available to compare")
    lang, _ = _resolve_lang(repo, explicit=payload.language)
    router_llm = _make_router(repo, operation="sota_matrix")
    return await generate_sota_matrix(router_llm, papers=papers, language=lang)


# ---------- Topic Groups ----------
@router.get("/projects/{project_id}/groups", response_model=list[TopicGroupOut])
async def list_groups(project_id: str, repo: Repository = Depends(get_repo)) -> list[TopicGroupOut]:
    return repo.list_topic_groups(project_id)


@router.post("/projects/{project_id}/groups", response_model=TopicGroupOut)
async def create_group(
    project_id: str, payload: TopicGroupCreate, repo: Repository = Depends(get_repo)
) -> TopicGroupOut:
    return repo.create_topic_group(project_id, payload)


@router.patch("/groups/{group_id}", response_model=TopicGroupOut)
async def update_group(
    group_id: str, payload: TopicGroupUpdate, repo: Repository = Depends(get_repo)
) -> TopicGroupOut:
    grp = repo.update_topic_group(group_id, payload)
    if not grp:
        raise HTTPException(status_code=404, detail="Topic group not found")
    return grp


@router.delete("/groups/{group_id}")
async def delete_group(group_id: str, repo: Repository = Depends(get_repo)) -> dict[str, bool]:
    ok = repo.delete_topic_group(group_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Topic group not found")
    return {"deleted": True}


@router.post("/projects/{project_id}/auto-group", response_model=list[TopicGroupOut])
async def auto_group_project(
    project_id: str,
    repo: Repository = Depends(get_repo),
    rag: HybridRAGEngine = Depends(get_rag),
) -> list[TopicGroupOut]:
    llm_router = _make_router(repo, operation="auto_group")
    lang, _ = _resolve_lang(repo)

    async def name_cluster(cluster_papers: list[PaperOut]) -> str:
        titles = "\n".join(f"- {p.title}" for p in cluster_papers[:8])
        resp = await llm_router.complete(
            system=f"Return ONLY a concise 2-4 word topic group name in {'Spanish' if lang == 'es' else 'English'}. No quotes, no punctuation.",
            prompt=f"Name the shared research topic for these papers:\n{titles}",
            profile="fast",
            reasoning="none",
        )
        return resp.text.strip().strip('"\' ')[:60] if resp and resp.text.strip() else ""

    return await rag.auto_cluster_project(project_id, name_generator=name_cluster)


# ---------- Papers ----------
@router.get("/papers", response_model=list[PaperOut])
async def list_papers(
    project_id: str | None = None,
    group_id: str | None = None,
    status: str | None = None,
    repo: Repository = Depends(get_repo),
) -> list[PaperOut]:
    return repo.list_papers(project_id=project_id, group_id=group_id, status=status)


@router.post("/projects/{project_id}/papers/upload", response_model=PaperOut)
async def upload_paper_pdf(
    project_id: str,
    file: UploadFile = File(...),
    resolve_remote: bool = Form(True),
    repo: Repository = Depends(get_repo),
    rag: HybridRAGEngine = Depends(get_rag),
) -> PaperOut:
    project = repo.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    paper_id = str(uuid.uuid4())
    dest_path, parsed = await _save_upload(repo, project_id, paper_id, file)
    llm_router = _make_router(repo, paper_id)
    lang, _ = _resolve_lang(repo)
    meta, short_summary, tags = await _extract_metadata(
        llm_router, parsed, file.filename or dest_path.name, lang, resolve_remote=resolve_remote
    )

    paper = repo.create_paper(
        paper_id=paper_id,
        project_id=project_id,
        title=meta["title"],
        authors=meta["authors"],
        year=meta["year"],
        doi=meta["doi"],
        arxiv_id=meta["arxiv_id"],
        venue=meta["venue"],
        abstract=meta["abstract"],
        csl_json=meta["csl_json"],
        file_path=str(dest_path),
        short_summary=short_summary,
        page_count=parsed.page_count,
        parsed_markdown=parsed.full_markdown,
        is_indexed=False,
    )
    if tags:
        repo.update_paper(paper.id, PaperUpdate(tags=tags))
    return await _index_paper(repo, rag, paper, parsed.sections, parsed.references)


class ImportIdentifierRequest(BaseModel):
    identifier: str = Field(..., min_length=3)  # DOI or arXiv ID


@router.post("/projects/{project_id}/papers/import-identifier", response_model=PaperOut)
async def import_paper_by_identifier(
    project_id: str,
    payload: ImportIdentifierRequest,
    repo: Repository = Depends(get_repo),
    rag: HybridRAGEngine = Depends(get_rag),
) -> PaperOut:
    project = repo.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")

    ident = payload.identifier.strip()
    arxiv_doi = re.search(r"10\.48550/arxiv\.(\d{4}\.\d{4,5}(?:v\d+)?)", ident, re.I)
    is_doi = not arxiv_doi and (ident.startswith("10.") or "doi.org/" in ident.lower())
    doi = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", ident, flags=re.I) if is_doi else ""
    arxiv_match = arxiv_doi or (None if is_doi else re.search(r"(\d{4}\.\d{4,5}(?:v\d+)?)", ident))
    arxiv_id = arxiv_match.group(1) if arxiv_match else ""

    ac_cfg = repo.get_all_settings().get("academic_search") or {}
    crossref_email = str(ac_cfg.get("crossref_email") or "").strip()
    s2_key = str((ac_cfg.get("semantic_scholar") or {}).get("api_key") or "").strip()
    unpaywall_enabled = bool(ac_cfg.get("unpaywall_enabled", True))

    if doi:
        fetched = (
            await fetch_crossref(doi, email=crossref_email)
            if crossref_email
            else await fetch_crossref(doi)
        )
    else:
        fetched = await fetch_arxiv(arxiv_id)
    remote: dict[str, Any] = dict(fetched or {})
    pdf_urls = [f"https://arxiv.org/pdf/{arxiv_id}.pdf"] if arxiv_id else []
    if doi or not remote:
        ref = f"DOI:{doi}" if doi else f"ARXIV:{re.sub(r'v[0-9]+$', '', arxiv_id)}" if arxiv_id else ""
        scholar = (
            await fetch_semantic_scholar_paper(ref, api_key=s2_key)
            if s2_key
            else await fetch_semantic_scholar_paper(ref)
        )
        if scholar:
            if scholar.get("pdf_url"):
                pdf_urls.append(scholar["pdf_url"])
            if scholar.get("arxiv_id") and not arxiv_id:
                pdf_urls.append(f"https://arxiv.org/pdf/{scholar['arxiv_id']}.pdf")
            for key in ("title", "authors", "year", "venue", "abstract", "arxiv_id"):
                if scholar.get(key) and not remote.get(key):
                    remote[key] = scholar[key]

    title = remote.get("title") or ident
    authors = remote.get("authors") or []
    year = remote.get("year")
    venue = remote.get("venue") or ("arXiv" if arxiv_id else "")
    abstract = remote.get("abstract") or ""
    arxiv_id = arxiv_id or remote.get("arxiv_id") or ""

    paper_id = str(uuid.uuid4())
    slug = re.sub(r"[^A-Za-z0-9]+", "_", title[:40])
    dest_path = _papers_dir(repo, project_id) / f"{paper_id[:8]}_{slug}.pdf"

    parsed: ParsedDocument | None = None
    for url in pdf_urls:
        if await download_pdf(url, dest_path):
            try:
                parsed = await asyncio.to_thread(parse_pdf, dest_path)
                break
            except Exception as exc:
                logger.warning("Downloaded PDF could not be parsed: %s", exc)
    if not parsed and doi and unpaywall_enabled and crossref_email:
        for url in await lookup_unpaywall_pdfs(doi, crossref_email):
            if url in pdf_urls:
                continue
            if await download_pdf(url, dest_path):
                try:
                    parsed = await asyncio.to_thread(parse_pdf, dest_path)
                    break
                except Exception as exc:
                    logger.warning("Unpaywall PDF could not be parsed: %s", exc)

    llm_router = _make_router(repo, paper_id)
    lang, _ = _resolve_lang(repo)
    tags: list[str] = []
    if parsed:
        extracted, short_summary, tags = await _extract_metadata(
            llm_router, parsed, dest_path.name, lang,
            resolve_remote=False, doi=doi, arxiv_id=arxiv_id,
        )
        # Registry metadata wins; the PDF only fills the gaps.
        title = remote.get("title") or extracted["title"]
        authors = authors or extracted["authors"]
        year = year or extracted["year"]
        venue = venue or extracted["venue"]
        abstract = abstract or extracted["abstract"]
        doi = doi or extracted["doi"]
        arxiv_id = arxiv_id or extracted["arxiv_id"]
        sections, references = parsed.sections, parsed.references
        page_count, markdown = parsed.page_count, parsed.full_markdown
    else:
        # No real PDF: keep registry metadata untouched and never re-parse the placeholder.
        extra = f"DOI: {doi}" if doi else f"arXiv: {arxiv_id}"
        _create_fallback_pdf(dest_path, title, authors, abstract, extra)
        tags = [METADATA_ONLY_TAG]
        body = abstract or f"{title}\n\n{', '.join(authors)}\n\n{_PLACEHOLDER_NOTE}"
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
            title=title, authors=authors, year=year, doi=doi,
            arxiv_id=arxiv_id, venue=venue, abstract=abstract,
        ),
        file_path=str(dest_path),
        short_summary=short_summary,
        page_count=page_count,
        parsed_markdown=markdown,
        is_indexed=False,
    )
    if tags:
        repo.update_paper(paper.id, PaperUpdate(tags=tags))
    return await _index_paper(repo, rag, paper, sections, references)


def _is_junk_title(title: str, paper: PaperOut) -> bool:
    """Titles left behind by placeholders or earlier parser mistakes."""
    lowered = title.strip().lower()
    return (
        is_placeholder_title(title)
        or lowered.startswith("10.")
        or bool(paper.doi and lowered == paper.doi.lower())
        or bool(paper.arxiv_id and lowered.replace("arxiv:", "") == paper.arxiv_id.lower())
        or "provided proper attribution" in lowered
    )


def _is_metadata_dump(text: str) -> bool:
    """The text of a generated placeholder page: title, author line and identifier."""
    head = text[:400]
    return "Authors:" in head and ("DOI:" in head or "arXiv:" in head)


def _is_junk_summary(summary: str, title: str) -> bool:
    text = summary.strip()
    return (
        not text
        or any(marker in text for marker in ("Imported metadata reference", "Authors:", "DOI:"))
        or text.lower() == title.strip().lower()
    )


def _is_junk_abstract(abstract: str) -> bool:
    head = abstract[:250]
    return (
        len(abstract.strip()) < 40
        or _is_metadata_dump(abstract)
        or "provided proper attribution" in head.lower()
        or _PLACEHOLDER_NOTE[:30] in abstract
        or ("@" in head and bool(re.search(r"Universit|Institut|Faculty|Department", abstract[:600])))
    )


@router.post("/papers/{paper_id}/attach-pdf", response_model=PaperOut)
async def attach_pdf(
    paper_id: str,
    file: UploadFile = File(...),
    resolve_remote: bool = Form(True),
    repo: Repository = Depends(get_repo),
    rag: HybridRAGEngine = Depends(get_rag),
) -> PaperOut:
    """Attaches or replaces the PDF of a paper, keeping curated metadata."""
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")

    dest_path, parsed = await _save_upload(repo, paper.project_id, paper.id, file)
    llm_router = _make_router(repo, paper_id)
    lang, _ = _resolve_lang(repo, paper)
    meta, summary, tags = await _extract_metadata(
        llm_router,
        parsed,
        file.filename or dest_path.name,
        lang,
        resolve_remote=resolve_remote,
        doi="" if is_placeholder_doi(paper.doi) else paper.doi,
        arxiv_id=paper.arxiv_id,
    )

    junk_title = _is_junk_title(paper.title, paper)
    junk_authors = all(a.strip().lower() in ("ieee", "unknown", "author") for a in paper.authors)
    junk_abstract = _is_junk_abstract(paper.abstract)
    title = meta["title"] if junk_title else paper.title
    authors = meta["authors"] if junk_authors and meta["authors"] else paper.authors
    abstract = meta["abstract"] if junk_abstract and meta["abstract"] else paper.abstract
    year = paper.year or meta["year"]
    doi = meta["doi"] if is_placeholder_doi(paper.doi) else paper.doi
    arxiv_id = paper.arxiv_id or meta["arxiv_id"]
    venue = paper.venue or meta["venue"]

    regenerate = (
        METADATA_ONLY_TAG in paper.tags
        or junk_title
        or junk_abstract
        or _is_junk_summary(paper.short_summary, paper.title)
    )
    kept_tags = [t for t in paper.tags if t != METADATA_ONLY_TAG]
    csl_json = build_csl_json(
        title=title, authors=authors, year=year, doi=doi,
        arxiv_id=arxiv_id, venue=venue, abstract=abstract,
    )
    if not junk_title and paper.csl_json.get("id"):
        csl_json["id"] = paper.csl_json["id"]  # keep existing \cite{} keys stable

    repo.update_paper(
        paper.id,
        PaperUpdate(
            title=title,
            authors=authors,
            year=year,
            doi=doi,
            arxiv_id=arxiv_id,
            venue=venue,
            abstract=abstract,
            short_summary=summary if regenerate else paper.short_summary,
            tags=kept_tags or tags,
        ),
    )
    repo.replace_paper_file(
        paper.id,
        file_path=str(dest_path),
        page_count=parsed.page_count,
        parsed_markdown=parsed.full_markdown,
        csl_json=csl_json,
    )
    repo.delete_blocks_by_type(paper.id, _GENERATED_BLOCKS)
    shutil.rmtree(_figures_dir(repo, paper.id), ignore_errors=True)
    if METADATA_ONLY_TAG in paper.tags:
        old_path = Path(paper.file_path)
        if old_path != dest_path:
            old_path.unlink(missing_ok=True)  # generated placeholder, nothing of the user's

    updated = repo.get_paper(paper.id)
    assert updated is not None
    return await _index_paper(repo, rag, updated, parsed.sections, parsed.references)


@router.get("/papers/{paper_id}/references")
async def list_paper_references(paper_id: str, repo: Repository = Depends(get_repo)) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    return {"references": await _references_for(repo, paper)}


@router.get("/papers/{paper_id}/suggested-questions")
async def suggested_questions(
    paper_id: str, language: str | None = None, repo: Repository = Depends(get_repo)
) -> dict[str, list[str]]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, language)
    cached = repo.find_cached_block(paper_id, "suggested_questions", lang, section_id="__meta__")
    if cached and cached.content.get("questions"):
        return {"questions": cached.content["questions"]}

    questions, from_llm = await generate_suggested_questions(
        _make_router(repo, paper_id),
        paper=paper,
        sections=repo.list_sections(paper_id),
        language=lang,
    )
    if from_llm:
        repo.upsert_cached_block(
            paper_id, "suggested_questions", lang, {"questions": questions}, section_id="__meta__"
        )
    return {"questions": questions}


@router.get("/papers/{paper_id}", response_model=PaperOut)
async def get_paper(paper_id: str, repo: Repository = Depends(get_repo)) -> PaperOut:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    return paper


@router.patch("/papers/{paper_id}", response_model=PaperOut)
async def update_paper(
    paper_id: str, payload: PaperUpdate, repo: Repository = Depends(get_repo)
) -> PaperOut:
    paper = repo.update_paper(paper_id, payload)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    _sync_bib_for_project(repo, paper.project_id)
    return paper


@router.delete("/papers/{paper_id}")
async def delete_paper(paper_id: str, repo: Repository = Depends(get_repo)) -> dict[str, bool]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    project_id = paper.project_id
    file_path = Path(paper.file_path)
    repo.delete_paper(paper_id)
    shutil.rmtree(_figures_dir(repo, paper_id), ignore_errors=True)
    if file_path.exists():
        try:
            file_path.unlink()
        except Exception:
            pass
    _sync_bib_for_project(repo, project_id)
    return {"deleted": True}


@router.get("/papers/{paper_id}/pdf")
async def get_paper_pdf(paper_id: str, repo: Repository = Depends(get_repo)) -> FileResponse:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    pdf_path = Path(paper.file_path)
    if not pdf_path.exists():
        raise HTTPException(status_code=404, detail="PDF file missing on disk")
    return FileResponse(str(pdf_path), media_type="application/pdf", filename=pdf_path.name)


@router.get("/papers/{paper_id}/sections", response_model=list[PaperSectionOut])
async def list_paper_sections(paper_id: str, repo: Repository = Depends(get_repo)) -> list[PaperSectionOut]:
    return repo.list_sections(paper_id)


@router.get("/papers/{paper_id}/markdown")
async def get_paper_markdown(paper_id: str, repo: Repository = Depends(get_repo)) -> dict[str, str]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    return {"paper_id": paper_id, "markdown": repo.get_paper_markdown(paper_id)}


@router.get("/papers/{paper_id}/bib", response_class=PlainTextResponse)
async def get_paper_bib(paper_id: str, repo: Repository = Depends(get_repo)) -> str:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    return generate_bibtex([paper])


@router.get("/papers/{paper_id}/citation-card")
async def get_inline_citation_card(
    paper_id: str,
    ref_number: int | None = Query(default=None),
    query: str = Query(default=""),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")

    lookup_text = query.strip()
    if ref_number is not None and not lookup_text:
        lookup_text = next(
            (r["raw"] for r in await _references_for(repo, paper) if r["number"] == ref_number), ""
        )
    if ref_number is not None and not lookup_text:
        md = repo.get_paper_markdown(paper_id)
        m = re.search(rf"\[{ref_number}\]\s+([^\n]+(?:\n(?!\[\d+\])[^\n]+)*)", md)
        if m:
            lookup_text = re.sub(r"\s+", " ", m.group(1)).strip()
        else:
            lookup_text = f"Reference [{ref_number}] from {paper.title}"

    local_papers = repo.list_papers()
    info = await lookup_citation_info(lookup_text, local_papers, enable_remote=True)
    info["ref_number"] = ref_number
    info["raw_reference"] = lookup_text
    return info


# ---------- Living Paper Blocks & Lazy Cached Comprehension ----------
@router.get("/papers/{paper_id}/blocks", response_model=list[LivingBlockOut])
async def list_living_blocks(
    paper_id: str, language: str | None = None, repo: Repository = Depends(get_repo)
) -> list[LivingBlockOut]:
    return repo.list_living_blocks(paper_id, language=language)


@router.post("/papers/{paper_id}/blocks", response_model=LivingBlockOut)
async def create_living_block(
    paper_id: str, payload: LivingBlockCreate, repo: Repository = Depends(get_repo)
) -> LivingBlockOut:
    return repo.create_living_block(paper_id, payload)


@router.patch("/blocks/{block_id}", response_model=LivingBlockOut)
async def update_living_block(
    block_id: str, payload: LivingBlockUpdate, repo: Repository = Depends(get_repo)
) -> LivingBlockOut:
    blk = repo.update_living_block(block_id, payload)
    if not blk:
        raise HTTPException(status_code=404, detail="Block not found")
    return blk


@router.delete("/blocks/{block_id}")
async def delete_living_block(block_id: str, repo: Repository = Depends(get_repo)) -> dict[str, bool]:
    ok = repo.delete_living_block(block_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Block not found")
    return {"deleted": True}


class LangForceRequest(BaseModel):
    language: str | None = None
    preserve_english_terms: bool | None = None
    force: bool = False


@router.post("/papers/{paper_id}/pre-reading", response_model=LivingBlockOut)
async def get_or_generate_pre_reading(
    paper_id: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> LivingBlockOut:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, preserve_en = _resolve_lang(repo, paper, payload.language)
    if payload.preserve_english_terms is not None:
        preserve_en = payload.preserve_english_terms

    if not payload.force:
        cached = repo.find_cached_block(paper_id, "pre_reading", lang, section_id="__pre__")
        if cached:
            return cached

    llm_router = _make_router(repo, paper_id)
    content = None
    if not payload.force:
        content = await _translated(
            repo, llm_router, paper_id, "pre_reading", lang, "__pre__", preserve_en
        )
    if content is None:
        content = await generate_pre_reading(
            llm_router,
            paper=paper,
            sections=repo.list_sections(paper_id),
            language=lang,
            preserve_english=preserve_en,
        )
    return repo.upsert_cached_block(
        paper_id, "pre_reading", lang, content, section_id="__pre__", order_index=0
    )


def _find_prerequisite(
    repo: Repository, paper_id: str, lang: str, prereq_id: str
) -> tuple[LivingBlockOut, dict[str, Any]]:
    cached = repo.find_cached_block(paper_id, "pre_reading", lang, section_id="__pre__")
    items = cached.content.get("prerequisites") if cached else None
    for prereq in items if isinstance(items, list) else []:
        if isinstance(prereq, dict) and prereq.get("id") == prereq_id:
            assert cached is not None
            return cached, prereq
    raise HTTPException(status_code=404, detail="Prerequisite not found")


@router.post("/papers/{paper_id}/prerequisites/{prereq_id}/deep-dive")
async def prerequisite_deep_dive(
    paper_id: str,
    prereq_id: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    """Writes one prerequisite's long explanation on first request and caches it."""
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, preserve_en = _resolve_lang(repo, paper, payload.language)
    if payload.preserve_english_terms is not None:
        preserve_en = payload.preserve_english_terms

    block, prereq = _find_prerequisite(repo, paper_id, lang, prereq_id)
    existing = prereq.get("deep_dive_markdown")
    if existing and not payload.force:
        return {
            "prereq_id": prereq_id,
            "deep_dive_markdown": existing,
            "generated_by": prereq.get("deep_dive_generated_by") or block.content.get("generated_by", ""),
        }

    llm_router = _make_router(repo, paper_id)
    markdown, from_llm = await generate_prerequisite_deep_dive(
        llm_router,
        paper=paper,
        sections=repo.list_sections(paper_id),
        prereq=prereq,
        language=lang,
        preserve_english=preserve_en,
    )
    generated_by = "local-extractor"
    if from_llm:
        provider, model = llm_router._pick_provider("balanced")
        generated_by = f"{provider}:{model}"
        # Re-read: another deep dive may have been saved while this one was being written.
        block, prereq = _find_prerequisite(repo, paper_id, lang, prereq_id)
        prereq["deep_dive_markdown"] = markdown
        prereq["deep_dive_generated_by"] = generated_by
        repo.upsert_cached_block(
            paper_id, "pre_reading", lang, block.content, section_id="__pre__", order_index=0
        )
    return {"prereq_id": prereq_id, "deep_dive_markdown": markdown, "generated_by": generated_by}


@router.post("/papers/{paper_id}/sections/{section_key}/easy-read", response_model=LivingBlockOut)
async def get_or_generate_section_easy_read(
    paper_id: str,
    section_key: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> LivingBlockOut:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    section = repo.get_section(paper_id, section_key)
    if not section:
        raise HTTPException(status_code=404, detail="Section not found")

    lang, preserve_en = _resolve_lang(repo, paper, payload.language)
    if payload.preserve_english_terms is not None:
        preserve_en = payload.preserve_english_terms

    if not payload.force:
        cached = repo.find_cached_block(paper_id, "section_bullets", lang, section_id=section.section_key)
        if cached:
            return cached

    llm_router = _make_router(repo, paper_id)
    content = None
    if not payload.force:
        content = await _translated(
            repo, llm_router, paper_id, "section_bullets", lang, section.section_key, preserve_en
        )
    if content is None:
        content = await generate_section_easy_read(
            llm_router, paper=paper, section=section, language=lang, preserve_english=preserve_en
        )
    return repo.upsert_cached_block(
        paper_id,
        "section_bullets",
        lang,
        content,
        section_id=section.section_key,
        order_index=10 + section.order_index,
    )


class PrepareSectionsRequest(BaseModel):
    language: Literal["en", "es"] | None = None
    preserve_english_terms: bool | None = None
    section_keys: list[str] | None = None


_SHORT_SECTION_CHARS = 1200
_NON_SUBSTANTIVE_RE = re.compile(
    r"reference|bibliograph|acknowledg|appendix|attention visualizations|availability|funding", re.I
)


def _default_prepare_targets(sections: list[PaperSectionOut], count: int = 4) -> list[PaperSectionOut]:
    body = [s for s in sections if s.content.strip() and not _NON_SUBSTANTIVE_RE.search(s.title)]
    substantive = [s for s in body if len(s.content) >= 300]
    return (substantive or body)[:count]


@router.post("/papers/{paper_id}/prepare-sections", response_model=list[LivingBlockOut])
async def prepare_sections(
    paper_id: str,
    payload: PrepareSectionsRequest = PrepareSectionsRequest(),
    repo: Repository = Depends(get_repo),
) -> list[LivingBlockOut]:
    """Generates Easy Read blocks for several sections in parallel, reusing cached ones."""
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, preserve_en = _resolve_lang(repo, paper, payload.language)
    if payload.preserve_english_terms is not None:
        preserve_en = payload.preserve_english_terms

    sections = repo.list_sections(paper_id)
    if payload.section_keys is None:
        targets = _default_prepare_targets(sections)
    else:
        by_key = {s.section_key: s for s in sections}
        targets = [by_key[k] for k in dict.fromkeys(payload.section_keys) if k in by_key]
        if payload.section_keys and not targets:
            raise HTTPException(status_code=404, detail="Section not found")

    llm_router = _make_router(repo, paper_id)
    has_llm = llm_router.has_provider("balanced")
    limit = asyncio.Semaphore(6)
    blocks: dict[str, LivingBlockOut] = {}

    def store(section: PaperSectionOut, content: dict[str, Any]) -> None:
        blocks[section.section_key] = repo.upsert_cached_block(
            paper_id,
            "section_bullets",
            lang,
            content,
            section_id=section.section_key,
            order_index=10 + section.order_index,
        )

    async def translate(section: PaperSectionOut) -> None:
        async with limit:
            content = await _translated(
                repo, llm_router, paper_id, "section_bullets", lang, section.section_key, preserve_en
            )
        if content:
            store(section, content)

    async def prepare(section: PaperSectionOut) -> None:
        async with limit:
            content = await generate_section_easy_read(
                llm_router, paper=paper, section=section, language=lang, preserve_english=preserve_en
            )
        if has_llm and content.get("generated_by") == "local-extractor":
            return  # the model call failed: do not cache the fallback over a later retry
        store(section, content)

    async def prepare_batch(group: list[PaperSectionOut]) -> None:
        async with limit:
            contents = await generate_sections_easy_read_batch(
                llm_router, paper=paper, sections=group, language=lang, preserve_english=preserve_en
            )
        for section in group:
            if section.section_key in contents:
                store(section, contents[section.section_key])
        await asyncio.gather(*(prepare(s) for s in group if s.section_key not in contents))

    for section in targets:
        cached = repo.find_cached_block(paper_id, "section_bullets", lang, section_id=section.section_key)
        if cached:
            blocks[section.section_key] = cached

    await asyncio.gather(*(translate(s) for s in targets if s.section_key not in blocks))
    pending = [s for s in targets if s.section_key not in blocks]
    short = [s for s in pending if len(s.content) < _SHORT_SECTION_CHARS] if has_llm else []
    groups = [short[i : i + 4] for i in range(0, len(short), 4)]
    # A batch of one saves nothing, so it goes through the normal prompt.
    groups = [g for g in groups if len(g) > 1]
    batched = {s.section_key for g in groups for s in g}
    await asyncio.gather(
        *(prepare_batch(g) for g in groups),
        *(prepare(s) for s in pending if s.section_key not in batched),
    )
    return [blocks[s.section_key] for s in targets if s.section_key in blocks]


class EquationRequest(BaseModel):
    equation_text: str = ""
    context_text: str = ""
    image_base64: str | None = None
    language: str | None = None
    pin: bool = False
    section_id: str = ""


@router.post("/papers/{paper_id}/equation-breakdown")
async def equation_breakdown(
    paper_id: str, payload: EquationRequest, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, payload.language)
    llm_router = _make_router(repo, paper_id)
    result = await generate_equation_breakdown(
        llm_router,
        paper=paper,
        equation_text=payload.equation_text,
        context_text=payload.context_text,
        language=lang,
        image_base64=payload.image_base64,
    )
    block = None
    if payload.pin:
        block = repo.create_living_block(
            paper_id,
            LivingBlockCreate(
                section_id=payload.section_id,
                block_type="equation_breakdown",
                language=lang,
                content=result,
            ),
        )
    return {"result": result, "pinned_block": block.model_dump() if block else None}


class TableFigureRequest(BaseModel):
    snippet: str = ""
    kind: str = "table"
    image_base64: str | None = None
    language: str | None = None
    pin: bool = False
    section_id: str = ""


@router.post("/papers/{paper_id}/table-figure")
async def table_figure_translate(
    paper_id: str, payload: TableFigureRequest, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, payload.language)
    llm_router = _make_router(repo, paper_id)
    result = await generate_table_figure_explanation(
        llm_router,
        paper=paper,
        snippet=payload.snippet,
        kind=payload.kind,
        language=lang,
        image_base64=payload.image_base64,
    )
    block = None
    if payload.pin:
        block = repo.create_living_block(
            paper_id,
            LivingBlockCreate(
                section_id=payload.section_id,
                block_type="table_figure",
                language=lang,
                content=result,
            ),
        )
    return {"result": result, "pinned_block": block.model_dump() if block else None}


@router.post("/papers/{paper_id}/notation-glossary")
async def paper_notation_glossary(
    paper_id: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, payload.language)
    if not payload.force:
        cached = repo.find_cached_block(paper_id, "notation_glossary", lang, section_id="__meta__")
        if cached:
            return cached.content
    sections = repo.list_sections(paper_id)
    llm_router = _make_router(repo, paper_id)
    result = await generate_notation_glossary(llm_router, paper=paper, sections=sections, language=lang)
    repo.upsert_cached_block(paper_id, "notation_glossary", lang, result, section_id="__meta__")
    return result


@router.post("/papers/{paper_id}/skimming-layers")
async def paper_skimming_layers(
    paper_id: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, payload.language)
    if not payload.force:
        cached = repo.find_cached_block(paper_id, "skimming_layers", lang, section_id="__meta__")
        if cached:
            return cached.content
    sections = repo.list_sections(paper_id)
    llm_router = _make_router(repo, paper_id)
    result = await generate_skimming_layers(llm_router, paper=paper, sections=sections, language=lang)
    repo.upsert_cached_block(paper_id, "skimming_layers", lang, result, section_id="__meta__")
    return result


@router.post("/papers/{paper_id}/reviewer2")
async def paper_reviewer2(
    paper_id: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, preserve_en = _resolve_lang(repo, paper, payload.language)
    if payload.preserve_english_terms is not None:
        preserve_en = payload.preserve_english_terms
    if not payload.force:
        cached = repo.find_cached_block(paper_id, "reviewer2", lang, section_id="__audit__")
        if cached:
            return cached.content
    llm_router = _make_router(repo, paper_id)
    result = None
    if not payload.force:
        result = await _translated(
            repo, llm_router, paper_id, "reviewer2", lang, "__audit__", preserve_en
        )
    if result is None:
        sections = repo.list_sections(paper_id)
        result = await generate_reviewer2_audit(
            llm_router, paper=paper, sections=sections, language=lang
        )
    repo.upsert_cached_block(paper_id, "reviewer2", lang, result, section_id="__audit__")
    return result


# ---------- Interactive Visualizations ----------
def _is_local_output(content: dict[str, Any]) -> bool:
    return str(content.get("generated_by") or "local").startswith("local")


def _cached_viz(
    repo: Repository,
    llm_router: LLMRouter,
    paper_id: str,
    block_type: str,
    lang: str,
    section_id: str,
) -> dict[str, Any] | None:
    """Cached visualisation, unless it is a local placeholder a model could now replace."""
    cached = repo.find_cached_block(paper_id, block_type, lang, section_id=section_id)
    if not cached or (_is_local_output(cached.content) and llm_router.has_provider()):
        return None
    return cached.content


def _store_viz(
    repo: Repository, paper_id: str, block_type: str, lang: str, section_id: str, result: dict[str, Any]
) -> None:
    """Only model output is cached: local fallbacks are free and must not outlive a failed call."""
    if not _is_local_output(result):
        repo.upsert_cached_block(paper_id, block_type, lang, result, section_id=section_id)


def _viz_key(prefix: str, value: str) -> str:
    return f"{prefix}:{hashlib.sha1(value.encode('utf-8')).hexdigest()[:12]}" if value else "__viz__"


@router.post("/papers/{paper_id}/visualizations/architecture-flow")
async def viz_architecture_flow(
    paper_id: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, preserve_en = _resolve_lang(repo, paper, payload.language)
    llm_router = _make_router(repo, paper_id)
    if not payload.force:
        cached = _cached_viz(repo, llm_router, paper_id, "diagram_reactflow", lang, "__viz__")
        if cached:
            return cached
        translated = await _translated(
            repo, llm_router, paper_id, "diagram_reactflow", lang, "__viz__", preserve_en
        )
        if translated:
            _store_viz(repo, paper_id, "diagram_reactflow", lang, "__viz__", translated)
            return translated
    sections = repo.list_sections(paper_id)
    result = await generate_architecture_flow(llm_router, paper=paper, sections=sections, language=lang)
    _store_viz(repo, paper_id, "diagram_reactflow", lang, "__viz__", result)
    return result


@router.post("/papers/{paper_id}/visualizations/algorithm-trace")
async def viz_algorithm_trace(
    paper_id: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, preserve_en = _resolve_lang(repo, paper, payload.language)
    llm_router = _make_router(repo, paper_id)
    if not payload.force:
        cached = _cached_viz(repo, llm_router, paper_id, "algorithm_trace", lang, "__viz__")
        if cached:
            return cached
        translated = await _translated(
            repo, llm_router, paper_id, "algorithm_trace", lang, "__viz__", preserve_en
        )
        if translated:
            _store_viz(repo, paper_id, "algorithm_trace", lang, "__viz__", translated)
            return translated
    sections = repo.list_sections(paper_id)
    result = await generate_algorithm_trace(llm_router, paper=paper, sections=sections, language=lang)
    _store_viz(repo, paper_id, "algorithm_trace", lang, "__viz__", result)
    return result


@router.post("/papers/{paper_id}/visualizations/prerequisite-graph")
async def viz_prerequisite_graph(
    paper_id: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, preserve_en = _resolve_lang(repo, paper, payload.language)
    llm_router = _make_router(repo, paper_id)
    if not payload.force:
        cached = _cached_viz(repo, llm_router, paper_id, "prerequisite_graph", lang, "__viz__")
        if cached:
            return enrich_prerequisite_graph(cached, paper, repo.list_papers())
        translated = await _translated(
            repo, llm_router, paper_id, "prerequisite_graph", lang, "__viz__", preserve_en
        )
        if translated:
            _store_viz(repo, paper_id, "prerequisite_graph", lang, "__viz__", translated)
            return enrich_prerequisite_graph(translated, paper, repo.list_papers())
    result = await generate_prerequisite_graph(
        llm_router,
        paper=paper,
        sections=repo.list_sections(paper_id),
        local_papers=repo.list_papers(),
        language=lang,
    )
    _store_viz(repo, paper_id, "prerequisite_graph", lang, "__viz__", result)
    return result


class TableChartRequest(BaseModel):
    table_text: str = ""
    language: str | None = None
    force: bool = False


@router.post("/papers/{paper_id}/visualizations/table-chart")
async def viz_table_chart(
    paper_id: str, payload: TableChartRequest, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, preserve_en = _resolve_lang(repo, paper, payload.language)
    table_text = payload.table_text if payload.table_text.strip() else ""
    cache_key = _viz_key("tbl", table_text)
    llm_router = _make_router(repo, paper_id)
    if not payload.force:
        cached = _cached_viz(repo, llm_router, paper_id, "table_chart", lang, cache_key)
        if cached:
            return cached
        translated = await _translated(
            repo, llm_router, paper_id, "table_chart", lang, cache_key, preserve_en
        )
        if translated:
            _store_viz(repo, paper_id, "table_chart", lang, cache_key, translated)
            return translated
    if not table_text:
        # Grab first table chunk if available; otherwise fall back to Results/Experiments sections
        with repo.db.connection() as conn:
            row = conn.execute(
                "SELECT content FROM chunks WHERE paper_id = ? AND chunk_type = 'table' LIMIT 1",
                (paper_id,),
            ).fetchone()
            if row:
                table_text = row["content"]
    if not table_text:
        secs = repo.list_sections(paper_id)
        prioritized = [
            s
            for s in secs
            if re.search(r"result|exp|eval|table|bench|compar", s.title, re.I)
        ] or secs
        parts: list[str] = []
        total = 0
        for s in prioritized:
            piece = f"## {s.title} (pp. {s.page_start}-{s.page_end})\n{s.content}\n"
            if total >= 16000:
                break
            remaining = 16000 - total
            parts.append(piece[:remaining])
            total += min(len(piece), remaining)
        table_text = "\n".join(parts)
    result = await generate_table_chart(llm_router, paper=paper, table_text=table_text, language=lang)
    _store_viz(repo, paper_id, "table_chart", lang, cache_key, result)
    return result


class MicroSimRequest(BaseModel):
    topic: str = ""
    language: str | None = None
    force: bool = False


@router.post("/papers/{paper_id}/visualizations/micro-sim")
async def viz_micro_sim(
    paper_id: str, payload: MicroSimRequest, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, payload.language)
    cache_key = _viz_key("sim", payload.topic.strip().lower())
    llm_router = _make_router(repo, paper_id)
    if not payload.force:
        cached = _cached_viz(repo, llm_router, paper_id, "micro_sim", lang, cache_key)
        if cached:
            return cached
    result = await generate_micro_simulation(
        llm_router,
        paper=paper,
        topic=payload.topic,
        sections=repo.list_sections(paper_id),
        language=lang,
    )
    _store_viz(repo, paper_id, "micro_sim", lang, cache_key, result)
    return result


# ---------- Visual Living Paper ----------
# Serialises extraction so concurrent requests cannot clear a directory another one is writing.
_figure_locks: dict[str, asyncio.Lock] = {}


async def _paper_figures(repo: Repository, paper: PaperOut, force: bool) -> list[dict[str, Any]]:
    fig_dir = _figures_dir(repo, paper.id)
    async with _figure_locks.setdefault(paper.id, asyncio.Lock()):
        if not force:
            cached = repo.find_cached_block(paper.id, "paper_figures", "raw", section_id="__meta__")
            if cached:
                figures = cached.content.get("figures", [])
                if all((fig_dir / f["image_filename"]).is_file() for f in figures):
                    return figures
        pdf_path = Path(paper.file_path)
        if not pdf_path.is_file():
            return []
        if force:
            shutil.rmtree(fig_dir, ignore_errors=True)
        try:
            figures = await asyncio.to_thread(
                extract_paper_figures, pdf_path, fig_dir, repo.list_sections(paper.id)
            )
        except Exception as exc:
            logger.warning("Figure extraction failed for %s: %s", paper.id, exc)
            return []
        repo.upsert_cached_block(
            paper.id, "paper_figures", "raw", {"figures": figures}, section_id="__meta__"
        )
        return figures


@router.get("/papers/{paper_id}/figures")
async def list_paper_figures(
    paper_id: str,
    language: str | None = None,
    force: bool = False,
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, language)
    figures = await _paper_figures(repo, paper, force)
    if not figures:
        return {"figures": []}

    cached = None
    if not force:
        cached = repo.find_cached_block(paper_id, "figure_explanations", lang, section_id="__meta__")
    explanations: dict[str, str] = cached.content.get("explanations", {}) if cached else {}
    if any(f["id"] not in explanations for f in figures):
        explanations, from_llm = await generate_figure_explanations(
            _make_router(repo, paper_id),
            paper=paper,
            figures=figures,
            sections=repo.list_sections(paper_id),
            language=lang,
        )
        # The offline fallback is never cached, so it cannot outlive adding a provider.
        if from_llm:
            repo.upsert_cached_block(
                paper_id,
                "figure_explanations",
                lang,
                {"explanations": explanations},
                section_id="__meta__",
            )
    return {
        "figures": [
            {
                **f,
                "image_url": f"/api/papers/{paper_id}/figures/{f['image_filename']}",
                "explanation": explanations.get(f["id"], ""),
            }
            for f in figures
        ]
    }


@router.get("/papers/{paper_id}/figures/{filename}")
async def get_paper_figure(
    paper_id: str, filename: str, repo: Repository = Depends(get_repo)
) -> FileResponse:
    if not re.fullmatch(r"[A-Za-z0-9_.-]+\.png", filename) or ".." in filename:
        raise HTTPException(status_code=400, detail="Invalid figure name")
    if not repo.get_paper(paper_id):
        raise HTTPException(status_code=404, detail="Paper not found")
    fig_dir = _figures_dir(repo, paper_id).resolve()
    path = (fig_dir / filename).resolve()
    if not path.is_relative_to(fig_dir):
        raise HTTPException(status_code=400, detail="Invalid figure name")
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Figure not found")
    return FileResponse(str(path), media_type="image/png")


def _slot_cache_key(slot: dict[str, Any]) -> tuple[str, str]:
    """The block the matching Studio route stores this visualisation under."""
    kind = slot.get("kind")
    if kind == "micro_sim":
        return "micro_sim", _viz_key("sim", str(slot.get("topic", "")).strip().lower())
    block_type = {
        "architecture": "diagram_reactflow",
        "algorithm": "algorithm_trace",
        "table_chart": "table_chart",
    }[str(kind)]
    return block_type, "__viz__"


@router.post("/papers/{paper_id}/visual-plan")
async def paper_visual_plan(
    paper_id: str,
    payload: LangForceRequest = LangForceRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, payload.language)
    llm_router = _make_router(repo, paper_id)

    cached = None
    if not payload.force:
        cached = repo.find_cached_block(paper_id, "visual_plan", lang, section_id="__meta__")
    if cached:
        plan = cached.content
    else:
        with repo.db.connection() as conn:
            chunks = [
                dict(row)
                for row in conn.execute(
                    "SELECT chunk_type, section_title FROM chunks WHERE paper_id = ?", (paper_id,)
                )
            ]
        plan = await generate_visual_plan(
            llm_router,
            paper=paper,
            sections=repo.list_sections(paper_id),
            chunks=chunks,
            language=lang,
        )
        _store_viz(repo, paper_id, "visual_plan", lang, "__meta__", plan)

    slots: list[dict[str, Any]] = []
    for slot in plan.get("slots", []):
        block_type, section_id = _slot_cache_key(slot)
        data = _cached_viz(repo, llm_router, paper_id, block_type, lang, section_id)
        slots.append({**slot, "cached": bool(data), "data": data})
    return {"generated_by": plan.get("generated_by", ""), "slots": slots}


# ---------- Highlights ----------
@router.get("/papers/{paper_id}/highlights", response_model=list[HighlightOut])
async def list_highlights(paper_id: str, repo: Repository = Depends(get_repo)) -> list[HighlightOut]:
    return repo.list_highlights(paper_id)


@router.post("/papers/{paper_id}/highlights", response_model=HighlightOut)
async def create_highlight(
    paper_id: str, payload: HighlightCreate, repo: Repository = Depends(get_repo)
) -> HighlightOut:
    return repo.create_highlight(paper_id, payload)


@router.patch("/highlights/{highlight_id}", response_model=HighlightOut)
async def update_highlight(
    highlight_id: str, payload: HighlightUpdate, repo: Repository = Depends(get_repo)
) -> HighlightOut:
    hl = repo.update_highlight(highlight_id, payload)
    if not hl:
        raise HTTPException(status_code=404, detail="Highlight not found")
    return hl


@router.delete("/highlights/{highlight_id}")
async def delete_highlight(highlight_id: str, repo: Repository = Depends(get_repo)) -> dict[str, bool]:
    ok = repo.delete_highlight(highlight_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Highlight not found")
    return {"deleted": True}


# ---------- Hybrid RAG Search ----------
@router.post("/search", response_model=list[SearchHit])
async def hybrid_search(payload: SearchRequest, rag: HybridRAGEngine = Depends(get_rag)) -> list[SearchHit]:
    return await rag.hybrid_search(
        query=payload.query,
        project_id=payload.project_id,
        paper_id=payload.paper_id,
        group_id=payload.group_id,
        top_k=payload.top_k,
        expand_window=payload.expand_window,
    )


@router.get("/search/index")
async def search_index_status(rag: HybridRAGEngine = Depends(get_rag)) -> dict[str, Any]:
    return index_status(rag)


class ModelDownloadRequest(BaseModel):
    model: str


@router.post("/search/model/download")
async def download_search_model(
    payload: ModelDownloadRequest, rag: HybridRAGEngine = Depends(get_rag)
) -> dict[str, Any]:
    if payload.model not in MODELS:
        raise HTTPException(status_code=404, detail="Unknown search model")
    if not downloader.running:
        threading.Thread(target=downloader.download, args=(payload.model,), daemon=True).start()
        await asyncio.sleep(0.1)  # let the first status already say "running"
    return index_status(rag)


# ---------- Multimodal Q&A Chat & Pinning ----------
@router.get("/papers/{paper_id}/chat", response_model=list[ChatMessageOut])
async def get_chat_history(paper_id: str, repo: Repository = Depends(get_repo)) -> list[ChatMessageOut]:
    return repo.list_chat_messages(paper_id=paper_id)


@router.delete("/papers/{paper_id}/chat")
async def clear_chat_history(paper_id: str, repo: Repository = Depends(get_repo)) -> dict[str, bool]:
    repo.clear_chat_messages(paper_id)
    return {"cleared": True}


def _chat_context(
    payload: ChatRequest, repo: Repository
) -> tuple[PaperOut | None, PaperSectionOut | None, str | None]:
    paper = repo.get_paper(payload.paper_id) if payload.paper_id else None
    if payload.paper_id and not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    section = (
        repo.get_section(payload.paper_id, payload.scope_ref)
        if payload.paper_id and payload.scope == "current_section" and payload.scope_ref
        else None
    )
    return paper, section, payload.project_id or (paper.project_id if paper else None)


def _add_message(
    repo: Repository, payload: ChatRequest, project_id: str | None, role: str, content: str, **extra: Any
) -> ChatMessageOut:
    return repo.add_chat_message(
        paper_id=payload.paper_id,
        project_id=project_id,
        scope=payload.scope,
        scope_ref=payload.scope_ref,
        role=role,
        content=content,
        **extra,
    )


async def _retrieve(payload: ChatRequest, rag: HybridRAGEngine, project_id: str | None) -> list[SearchHit]:
    search_paper_id = payload.paper_id if payload.scope in ("full_paper", "current_section", "visual_crop") else None
    search_group_id = payload.scope_ref if payload.scope == "topic_group" and payload.scope_ref else None
    return await rag.hybrid_search(
        query=payload.question + (f" {payload.crop_text}" if payload.crop_text else ""),
        project_id=project_id if payload.scope == "topic_group" and not search_group_id else None,
        paper_id=search_paper_id,
        group_id=search_group_id,
        top_k=6,
        expand_window=True,
    )


@router.post("/chat")
async def chat_qa(
    payload: ChatRequest,
    repo: Repository = Depends(get_repo),
    rag: HybridRAGEngine = Depends(get_rag),
) -> dict[str, Any]:
    paper, section, project_id = _chat_context(payload, repo)
    hits = await _retrieve(payload, rag, project_id)
    user_msg = _add_message(repo, payload, project_id, "user", payload.question)
    lang, _ = _resolve_lang(repo, paper, payload.language)
    answer_text, citations, visual = await answer_rag_question(
        _make_router(repo, payload.paper_id or ""),
        question=payload.question,
        hits=hits,
        scope=payload.scope,
        paper=paper,
        section=section,
        crop_text=payload.crop_text,
        crop_image_base64=payload.crop_image_base64,
        language=lang,
    )
    assistant_msg = _add_message(
        repo, payload, project_id, "assistant", answer_text, citations=citations, visual=visual
    )
    return {
        "user_message": user_msg.model_dump(),
        "assistant_message": assistant_msg.model_dump(),
    }


def _sse(event: str, data: dict[str, Any]) -> dict[str, str]:
    return {"event": event, "data": json.dumps(data)}


async def _iterate_text(text: str) -> AsyncIterator[str]:
    for piece in re.findall(r"\S+\s*|\s+", text):
        yield piece


def _save_partial(
    repo: Repository,
    *,
    paper_id: str | None,
    project_id: str | None,
    scope: str,
    scope_ref: str,
    content: str,
    citations: list[CitationChip],
    replace: bool,
) -> ChatMessageOut:
    """
    Stores a stopped answer once.

    A disconnect and the client's POST can both report the same answer, in either order. The
    client's text is what the user saw, so only it (``replace``) overwrites an existing copy.
    """
    last = repo.last_chat_message(paper_id=paper_id, project_id=project_id, scope=scope, scope_ref=scope_ref)
    if last and last.role == "assistant":
        saved, new = last.content.strip(), content.strip()
        if saved.startswith(new) or new.startswith(saved):
            if not replace:
                return last
            return repo.update_chat_message(last.id, content=new, citations=citations or last.citations)
    return repo.add_chat_message(
        paper_id=paper_id,
        project_id=project_id,
        scope=scope,
        scope_ref=scope_ref,
        role="assistant",
        content=content.strip(),
        citations=citations,
    )


class PartialChatRequest(BaseModel):
    content: str = Field(..., min_length=1)
    scope: Literal["full_paper", "current_section", "visual_crop", "topic_group"] = "full_paper"
    scope_ref: str = ""
    citations: list[CitationChip] = Field(default_factory=list)


@router.post("/papers/{paper_id}/chat/partial", response_model=ChatMessageOut)
async def save_partial_chat_answer(
    paper_id: str, payload: PartialChatRequest, repo: Repository = Depends(get_repo)
) -> ChatMessageOut:
    """Keeps the exact prefix a client had received when it stopped a streaming answer."""
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    if not payload.content.strip():
        raise HTTPException(status_code=422, detail="Content is empty")
    return _save_partial(
        repo,
        paper_id=paper_id,
        project_id=paper.project_id,
        scope=payload.scope,
        scope_ref=payload.scope_ref,
        content=payload.content,
        citations=payload.citations,
        replace=True,
    )


@router.post("/chat/stream")
async def chat_qa_stream(
    payload: ChatRequest,
    repo: Repository = Depends(get_repo),
    rag: HybridRAGEngine = Depends(get_rag),
) -> EventSourceResponse:
    """
    SSE: ``user``, ``meta``, ``delta``* then ``done``, or ``error``.

    If the client disconnects mid-answer, the text generated so far is kept in the history.
    """
    paper, section, project_id = _chat_context(payload, repo)

    async def event_gen() -> AsyncIterator[dict[str, str]]:
        pieces: list[str] = []
        citations: list[CitationChip] = []
        saved = False
        try:
            user_msg = _add_message(repo, payload, project_id, "user", payload.question)
            yield _sse("user", user_msg.model_dump())

            hits = await _retrieve(payload, rag, project_id)
            lang, _ = _resolve_lang(repo, paper, payload.language)
            prompt = build_rag_prompt(
                question=payload.question,
                hits=hits,
                scope=payload.scope,
                paper=paper,
                section=section,
                crop_text=payload.crop_text,
                language=lang,
            )
            stream = _make_router(repo, payload.paper_id or "").stream_complete(
                system=prompt.system,
                prompt=prompt.prompt,
                profile="balanced",
                reasoning="low",
                operation="rag_chat",
                image_base64=payload.crop_image_base64,
            )
            citations = prompt.citations
            if stream:
                provider, model, deltas = stream
            else:
                provider, model = "local", "local-rag"
                deltas = _iterate_text(local_rag_answer(payload.question, hits, lang))
            yield _sse(
                "meta",
                {
                    "provider": provider,
                    "model": model,
                    "citations": [c.model_dump() for c in prompt.citations],
                },
            )

            async for delta in deltas:
                if delta:
                    pieces.append(delta)
                    yield _sse("delta", {"delta": delta})
            answer = "".join(pieces).strip()
            if not answer:
                raise LLMError(f"{provider} returned an empty answer")

            assistant_msg = _add_message(
                repo, payload, project_id, "assistant", answer, citations=prompt.citations
            )
            saved = True
            yield _sse("done", assistant_msg.model_dump())
        except (asyncio.CancelledError, GeneratorExit):
            # Stopped or disconnected. No awaits here: they would be cancelled as well.
            if not saved and "".join(pieces).strip():
                try:
                    _save_partial(
                        repo,
                        paper_id=payload.paper_id,
                        project_id=project_id,
                        scope=payload.scope,
                        scope_ref=payload.scope_ref,
                        content="".join(pieces),
                        citations=citations,
                        replace=False,
                    )
                except Exception:
                    logger.exception("Could not save the partial chat answer")
            raise
        except LLMError as exc:
            logger.warning("Chat stream failed: %s", exc)
            yield _sse("error", {"error": str(exc)})
        except Exception as exc:
            logger.exception("Chat stream failed")
            yield _sse("error", {"error": f"Chat failed ({type(exc).__name__})"})

    return EventSourceResponse(event_gen())


class PinQARequest(BaseModel):
    question: str
    answer: str
    section_id: str = ""
    citations: list[dict[str, Any]] = Field(default_factory=list)
    language: str = "en"


@router.post("/papers/{paper_id}/pin-qa", response_model=LivingBlockOut)
async def pin_qa_to_paper(
    paper_id: str, payload: PinQARequest, repo: Repository = Depends(get_repo)
) -> LivingBlockOut:
    return repo.create_living_block(
        paper_id,
        LivingBlockCreate(
            section_id=payload.section_id,
            block_type="pinned_qa",
            language=payload.language,
            content={
                "question": payload.question,
                "answer": payload.answer,
                "citations": payload.citations,
            },
        ),
    )


# ---------- Token & Cost Usage ----------
@router.get("/usage")
async def get_usage(
    paper_id: str | None = None,
    days: int = Query(default=30, ge=1, le=365),
    hours: int | None = Query(default=None, ge=1, le=720),
    actor_type: str | None = Query(default=None, pattern="^(human|agent)$"),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    return repo.get_usage_summary(
        paper_id=paper_id, days=days, hours=hours, actor_type=actor_type
    )


@router.delete("/usage")
async def delete_usage(repo: Repository = Depends(get_repo)) -> dict[str, int]:
    return {"cleared": repo.clear_usage()}


# ---------- Settings, Providers & MCP Info ----------
def _mask_key_dict(entries: dict[str, Any]) -> dict[str, Any]:
    masked: dict[str, Any] = {}
    for name, cfg in entries.items():
        if isinstance(cfg, dict) and "api_key" in cfg:
            key = str(cfg.get("api_key") or "")
            cfg = {**cfg, "has_api_key": bool(key)}
            if key:
                cfg["api_key"] = _KEY_MASK + (key[-4:] if len(key) >= 4 else "")
        masked[name] = cfg
    return masked


def _mask_settings(data: dict[str, Any]) -> dict[str, Any]:
    """Copy of the settings that is safe to send to a client: API keys show their last 4 chars."""
    out = dict(data)
    providers = out.get("providers")
    if isinstance(providers, dict):
        masked: dict[str, Any] = {}
        for name, cfg in providers.items():
            if isinstance(cfg, dict):
                key = str(cfg.get("api_key") or "")
                cfg = {**cfg, "has_api_key": bool(key)}
                if key:
                    cfg["api_key"] = _KEY_MASK + (key[-4:] if len(key) >= 4 else "")
            masked[name] = cfg
        out["providers"] = masked
    academic = out.get("academic_search")
    if isinstance(academic, dict):
        out["academic_search"] = _mask_key_dict(academic)
    return out


def _restore_keys(incoming: dict[str, Any], stored: dict[str, Any]) -> dict[str, Any]:
    """
    Providers/services to persist. A masked or omitted key keeps the stored one; "" clears it.

    Entries absent from the patch are kept, so a partial update cannot drop a key.
    """
    merged = dict(stored)
    for name, cfg in incoming.items():
        if not isinstance(cfg, dict):
            merged[name] = cfg
            continue
        new = {k: v for k, v in cfg.items() if k != "has_api_key"}
        old_key = str((stored.get(name) or {}).get("api_key") or "")
        key = new.get("api_key")
        if key is None or str(key).startswith(_KEY_MASK[:4]):
            if old_key or "api_key" in new:
                new["api_key"] = old_key
        merged[name] = new
    return merged


@router.get("/settings")
async def get_settings(repo: Repository = Depends(get_repo)) -> dict[str, Any]:
    return _mask_settings(repo.get_all_settings())


@router.patch("/settings")
async def patch_settings(payload: dict[str, Any], repo: Repository = Depends(get_repo)) -> dict[str, Any]:
    if "providers" in payload:
        if not isinstance(payload["providers"], dict):
            raise HTTPException(status_code=422, detail="providers must be an object")
        stored = repo.get_all_settings().get("providers") or {}
        payload = {**payload, "providers": _restore_keys(payload["providers"], stored)}
    if "academic_search" in payload:
        if not isinstance(payload["academic_search"], dict):
            raise HTTPException(status_code=422, detail="academic_search must be an object")
        stored_ac = repo.get_all_settings().get("academic_search") or {}
        payload = {**payload, "academic_search": _restore_keys(payload["academic_search"], stored_ac)}
    updated = repo.update_settings(payload)
    _models_cache.invalidate()
    return _mask_settings(updated)


class _ModelsCache:
    """Model catalogs for one workspace, kept briefly so the UI can ask often."""

    TTL = 300.0

    def __init__(self) -> None:
        self.generation = 0
        self._entry: tuple[str, float, dict[str, Any]] | None = None

    def invalidate(self) -> None:
        self.generation += 1
        self._entry = None

    def get(self, key: str) -> dict[str, Any] | None:
        if self._entry and self._entry[0] == key and time.monotonic() < self._entry[1]:
            return self._entry[2]
        return None

    def put(self, key: str, generation: int, value: dict[str, Any]) -> None:
        # A fetch that started before a settings change must not be cached after it.
        if generation == self.generation:
            self._entry = (key, time.monotonic() + self.TTL, value)


_models_cache = _ModelsCache()


@router.get("/providers/models")
async def provider_models(
    refresh: bool = False, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    if refresh:
        _models_cache.invalidate()
    key = str(repo.db.db_path)
    if cached := _models_cache.get(key):
        return cached
    generation = _models_cache.generation
    catalog = await fetch_provider_models(repo.get_all_settings())
    _models_cache.put(key, generation, catalog)
    return catalog


@router.get("/providers/detect")
async def detect_providers(repo: Repository = Depends(get_repo)) -> dict[str, Any]:
    return await LLMRouter.detect_local_providers(repo.get_all_settings())


@router.get("/mcp/info")
async def mcp_info() -> dict[str, Any]:
    from backend.mcp.server import (
        MCP_PROMPTS_MANIFEST,
        MCP_RESOURCES_MANIFEST,
        MCP_TOOLS_MANIFEST,
    )

    http_url = f"http://{settings.host}:{settings.port}/mcp"
    try:
        entry: dict[str, Any] = mcp_clients.server_entry()
        problem = ""
    except AgentActionError as exc:
        entry, problem = {}, f"{exc.message} {exc.suggested_fix}"
    return {
        "server_name": "folia",
        "tools": list(MCP_TOOLS_MANIFEST),
        "resources": list(MCP_RESOURCES_MANIFEST),
        "prompts": list(MCP_PROMPTS_MANIFEST),
        "streamable_http_url": http_url,
        "problem": problem,
        "config_snippet": {"mcpServers": {"folia": entry}} if entry else {},
        "http_config_snippet": {
            "mcpServers": {
                "folia": {"url": http_url, "headers": {"Authorization": "Bearer <TOKEN>"}},
            }
        },
        # The extension carries the bridge program, which a source checkout may not have built.
        "has_extension": mcp_clients.bridge_executable() is not None,
    }


@router.get("/mcp/clients")
def list_mcp_clients() -> dict[str, Any]:
    """The agent apps that Folia can connect to, and whether each one is connected."""
    return {"clients": mcp_clients.list_apps()}


@router.put("/mcp/clients/{app_id}")
def connect_mcp_client(app_id: str) -> dict[str, Any]:
    return _change_mcp_client(mcp_clients.connect, app_id)


@router.delete("/mcp/clients/{app_id}")
def disconnect_mcp_client(app_id: str) -> dict[str, Any]:
    return _change_mcp_client(mcp_clients.disconnect, app_id)


def _change_mcp_client(change: Callable[[str], dict[str, Any]], app_id: str) -> dict[str, Any]:
    try:
        return change(app_id)
    except AgentActionError as exc:
        raise HTTPException(exc.http_status, f"{exc.message} {exc.suggested_fix}") from exc
    except OSError as exc:
        raise HTTPException(500, f"Could not write the app's configuration: {exc}") from exc


@router.get("/mcp/bundle")
def download_mcp_bundle() -> Response:
    from backend.mcp.server import TOOLS

    tools = [{"name": t.fn.__name__, "description": t.title} for t in TOOLS]
    try:
        data = mcp_clients.desktop_extension(tools)
    except AgentActionError as exc:
        raise HTTPException(exc.http_status, f"{exc.message} {exc.suggested_fix}") from exc
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": 'attachment; filename="folia.mcpb"'},
    )


# ---------- Studio 2.0: Artifact Library ----------
StudioKind = Literal[
    "architecture",
    "algorithm",
    "algorithm_spec",
    "prereq",
    "table_chart",
    "micro_sim",
    "custom_lab",
    "reviewer2",
]
_MAX_INITIAL_DATA = 2_000_000
_MAX_MULTI_PAPERS = 8


class CreatePaperArtifactRequest(BaseModel):
    kind: StudioKind = "custom_lab"
    title: str = Field("", max_length=200)
    prompt: str = Field("", max_length=8000)
    scope_type: Literal["paper", "section", "figure", "crop"] = "paper"
    scope_ref: str = Field("", max_length=200)
    crop_text: str = Field("", max_length=40000)
    crop_image_base64: str | None = Field(None, max_length=16_000_000)
    language: str | None = None
    initial_data: dict[str, Any] | None = None
    refine_instruction: str = Field("", max_length=8000)


class CreateProjectArtifactRequest(BaseModel):
    group_id: str = ""
    kind: Literal["custom_lab", "table_chart", "architecture"] = "custom_lab"
    title: str = Field("", max_length=200)
    prompt: str = Field("", max_length=8000)
    language: str | None = None


class RefineArtifactRequest(BaseModel):
    instruction: str = Field(..., max_length=8000)
    language: str | None = None


class UpdateArtifactRequest(BaseModel):
    title: str | None = Field(None, max_length=200)
    current_version: int | None = None


class PinArtifactRequest(BaseModel):
    section_id: str = ""


def _artifact_or_404(repo: Repository, artifact_id: str) -> StudioArtifactOut:
    artifact = repo.get_artifact(artifact_id)
    if not artifact:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return artifact


async def _resolve_scope(
    repo: Repository, paper: PaperOut, scope_type: str, scope_ref: str, crop_text: str = ""
) -> tuple[str, str]:
    """``(scope_text, scope_label)``. A whole-paper scope has no text of its own."""
    if scope_type == "section":
        section = repo.get_section(paper.id, scope_ref)
        if not section:
            raise HTTPException(status_code=404, detail="Section not found")
        return clean_extracted_text(section.content), section.title
    if scope_type == "figure":
        figures = await _paper_figures(repo, paper, False)
        figure = next((f for f in figures if f["id"] == scope_ref), None)
        if not figure:
            raise HTTPException(status_code=404, detail="Figure not found")
        label = str(figure.get("label") or scope_ref)
        text = f"{label} (p. {figure.get('page_number', '?')}) caption: {figure.get('caption', '')}"
        section = repo.get_section(paper.id, str(figure.get("section_key", "")))
        if section:
            text += f"\n\nSection '{section.title}':\n{clean_extracted_text(section.content)[:8000]}"
        return text, label
    if scope_type == "crop":
        label = f"Cropped region ({scope_ref})" if scope_ref else "Cropped region"
        return crop_text.strip(), label
    return "", paper.title


class AlgorithmSpecRequest(BaseModel):
    focus: str = Field("", max_length=2000)
    save_artifact: bool = True
    language: str | None = None


@router.post("/papers/{paper_id}/algorithm-spec")
async def paper_algorithm_spec(
    paper_id: str,
    payload: AlgorithmSpecRequest = AlgorithmSpecRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    from backend.agent.service import extract_algorithm_spec_for_paper

    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, payload.language)
    principal = current_principal()
    llm_router = (
        make_agent_router(repo, paper_id, "algorithm_spec")
        if principal and principal.actor_type == "agent"
        else _make_router(repo, paper_id, "algorithm_spec")
    )
    try:
        return await extract_algorithm_spec_for_paper(
            repo,
            llm_router,
            paper_id=paper_id,
            focus=payload.focus,
            save_artifact=payload.save_artifact,
            language=lang,
        )
    except AgentActionError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.to_envelope()) from exc


@router.get("/papers/{paper_id}/studio/artifacts", response_model=list[StudioArtifactOut])
async def list_paper_studio_artifacts(
    paper_id: str, repo: Repository = Depends(get_repo)
) -> list[StudioArtifactOut]:
    if not repo.get_paper(paper_id):
        raise HTTPException(status_code=404, detail="Paper not found")
    return repo.list_paper_artifacts(paper_id)


@router.post("/papers/{paper_id}/studio/artifacts", response_model=StudioArtifactOut)
async def create_paper_studio_artifact(
    paper_id: str,
    payload: CreatePaperArtifactRequest,
    repo: Repository = Depends(get_repo),
) -> StudioArtifactOut:
    paper = repo.get_paper(paper_id)
    if not paper:
        raise HTTPException(status_code=404, detail="Paper not found")
    lang, _ = _resolve_lang(repo, paper, payload.language)

    initial = payload.initial_data
    if initial is not None and (not initial or len(json.dumps(initial)) > _MAX_INITIAL_DATA):
        raise HTTPException(status_code=400, detail="initial_data is empty or too large")
    crop_image = payload.crop_image_base64 if payload.scope_type == "crop" else None
    if payload.scope_type == "crop" and initial is None and not (payload.crop_text.strip() or crop_image):
        raise HTTPException(status_code=400, detail="A crop needs crop_text or crop_image_base64")

    scope_text, scope_label = await _resolve_scope(
        repo, paper, payload.scope_type, payload.scope_ref, payload.crop_text
    )
    sections = repo.list_sections(paper_id)
    llm_router = _make_router(repo, paper_id)
    prompt = payload.prompt.strip()

    if initial is not None:
        data = initial
    else:
        data = await generate_scoped_artifact(
            llm_router,
            kind=payload.kind,
            paper=paper,
            sections=sections,
            local_papers=repo.list_papers(),
            prompt=prompt,
            scope_text=scope_text,
            scope_label=scope_label,
            image_base64=crop_image,
            language=lang,
        )

    fallback_title = prompt[:80] or f"{payload.kind.replace('_', ' ').title()} · {scope_label[:60]}"
    title = payload.title.strip() or str(data.get("title") or "").strip()[:200] or fallback_title
    artifact = repo.create_artifact(
        paper_id=paper.id,
        project_id=paper.project_id,
        kind=payload.kind,
        title=title,
        data=data,
        prompt=prompt,
        scope_type=payload.scope_type,
        scope_ref=payload.scope_ref,
        language=lang,
    )

    instruction = payload.refine_instruction.strip()
    if initial is None or not instruction:
        return artifact
    refined = await refine_studio_artifact(
        llm_router,
        kind=payload.kind,
        current_data=initial,
        instruction=instruction,
        context_text=_scope_context(scope_text, scope_label),
        cached_context=canonical_paper_context(paper, sections),
        title=title,
        language=lang,
    )
    if payload.kind == "prereq":
        refined = enrich_prerequisite_graph(refined, paper, repo.list_papers())
    updated = repo.append_artifact_version(artifact.id, instruction, refined)
    assert updated is not None
    return updated


def _scope_context(scope_text: str, scope_label: str) -> str:
    """The part of the paper an artifact is about; the paper itself travels as cached context."""
    return f"The artifact is about {scope_label}:\n{scope_text[:10000]}\n" if scope_text else ""


def _group_papers(repo: Repository, project_id: str, group_id: str) -> tuple[list[PaperOut], list[str]]:
    """Up to eight papers of a project or topic group, with their aligned digests."""
    papers = repo.list_papers(project_id=project_id, group_id=group_id or None)[:_MAX_MULTI_PAPERS]
    share = 48000 // max(1, len(papers))
    return papers, [multi_paper_digest(p, repo.list_sections(p.id), share) for p in papers]


@router.post("/studio/artifacts/{artifact_id}/refine", response_model=StudioArtifactOut)
async def refine_artifact(
    artifact_id: str,
    payload: RefineArtifactRequest,
    repo: Repository = Depends(get_repo),
) -> StudioArtifactOut:
    instruction = payload.instruction.strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="Instruction is empty")
    artifact = _artifact_or_404(repo, artifact_id)

    paper = repo.get_paper(artifact.paper_id) if artifact.paper_id else None
    lang, _ = _resolve_lang(repo, paper, payload.language or artifact.language)
    shared = None
    if paper:
        try:
            # A crop's text is not stored; the section or figure behind the artifact may be gone.
            scope_text, scope_label = await _resolve_scope(
                repo, paper, artifact.scope_type, artifact.scope_ref
            )
        except HTTPException:
            scope_text, scope_label = "", ""
        context = _scope_context(scope_text, scope_label)
        shared = canonical_paper_context(paper, repo.list_sections(paper.id))
    else:
        papers, digests = _group_papers(repo, artifact.project_id or "", artifact.group_id)
        context = multi_paper_context(papers, digests)

    data = await refine_studio_artifact(
        _make_router(repo, artifact.paper_id or ""),
        kind=artifact.kind,
        current_data=artifact.current_data(),
        instruction=instruction,
        context_text=context,
        cached_context=shared,
        title=artifact.title,
        language=lang,
    )
    if paper and artifact.kind == "prereq":
        data = enrich_prerequisite_graph(data, paper, repo.list_papers())
    updated = repo.append_artifact_version(artifact_id, instruction, data)
    if not updated:
        raise HTTPException(status_code=404, detail="Artifact not found")
    return updated


@router.patch("/studio/artifacts/{artifact_id}", response_model=StudioArtifactOut)
async def update_studio_artifact(
    artifact_id: str,
    payload: UpdateArtifactRequest,
    repo: Repository = Depends(get_repo),
) -> StudioArtifactOut:
    artifact = _artifact_or_404(repo, artifact_id)
    title = payload.title.strip() if payload.title is not None else None
    if title == "":
        raise HTTPException(status_code=400, detail="Title is empty")
    number = payload.current_version
    if number is not None and not 1 <= number <= len(artifact.versions):
        raise HTTPException(status_code=400, detail="Version out of range")
    updated = repo.update_artifact(artifact_id, title=title, current_version=number)
    assert updated is not None
    return updated


@router.delete("/studio/artifacts/{artifact_id}")
async def delete_studio_artifact(
    artifact_id: str, repo: Repository = Depends(get_repo)
) -> dict[str, bool]:
    # A pinned Living Paper block keeps its own snapshot, so it is left in place.
    if not repo.delete_artifact(artifact_id):
        raise HTTPException(status_code=404, detail="Artifact not found")
    return {"deleted": True}


@router.post("/studio/artifacts/{artifact_id}/pin")
async def pin_studio_artifact(
    artifact_id: str,
    payload: PinArtifactRequest = PinArtifactRequest(),
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    artifact = _artifact_or_404(repo, artifact_id)
    if not artifact.paper_id:
        raise HTTPException(status_code=400, detail="Multi-paper artifacts cannot be pinned to a paper")
    content = {
        "artifact_id": artifact.id,
        "kind": artifact.kind,
        "title": artifact.title,
        "version": artifact.current_version,
        "data": artifact.current_data(),
    }
    block = None
    if artifact.pinned_block_id:
        block = repo.update_living_block(
            artifact.pinned_block_id,
            LivingBlockUpdate(section_id=payload.section_id, content=content),
        )
    if not block:
        block = repo.create_living_block(
            artifact.paper_id,
            LivingBlockCreate(
                section_id=payload.section_id,
                block_type="studio_artifact",
                language=artifact.language,
                content=content,
            ),
        )
    updated = repo.update_artifact(artifact_id, pinned_block_id=block.id)
    assert updated is not None
    return {"artifact": updated.model_dump(), "block": block.model_dump()}


@router.get("/projects/{project_id}/studio/artifacts", response_model=list[StudioArtifactOut])
async def list_project_studio_artifacts(
    project_id: str, group_id: str = "", repo: Repository = Depends(get_repo)
) -> list[StudioArtifactOut]:
    if not repo.get_project(project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    return repo.list_project_artifacts(project_id, group_id)


@router.post("/projects/{project_id}/studio/artifacts", response_model=StudioArtifactOut)
async def create_project_studio_artifact(
    project_id: str,
    payload: CreateProjectArtifactRequest,
    repo: Repository = Depends(get_repo),
) -> StudioArtifactOut:
    project = repo.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    scope_name = project.name
    if payload.group_id:
        group = next((g for g in repo.list_topic_groups(project_id) if g.id == payload.group_id), None)
        if not group:
            raise HTTPException(status_code=404, detail="Topic group not found")
        scope_name = group.name
    papers, digests = _group_papers(repo, project_id, payload.group_id)
    if not papers:
        raise HTTPException(status_code=400, detail="No papers available to compare")

    lang, _ = _resolve_lang(repo, explicit=payload.language)
    prompt = payload.prompt.strip()
    data = await generate_multi_paper_artifact(
        _make_router(repo),
        project_name=scope_name,
        papers=papers,
        paper_digests=digests,
        kind=payload.kind,
        prompt=prompt,
        language=lang,
    )
    title = payload.title.strip() or str(data.get("title") or "").strip()[:200] or prompt[:80] or scope_name
    return repo.create_artifact(
        project_id=project_id,
        group_id=payload.group_id,
        kind=payload.kind,
        title=title,
        data=data,
        prompt=prompt,
        scope_type="group" if payload.group_id else "project",
        scope_ref=payload.group_id or project_id,
        language=lang,
    )


# ---------- Discover (AI-Assisted Academic Paper Search) ----------
DiscoverSource = Literal["openalex", "semantic_scholar", "arxiv"]
DiscoverPdfStatus = Literal["direct", "unpaywall_possible", "paywall"]


class DiscoverCandidate(BaseModel):
    candidate_id: str = ""
    title: str = Field(..., min_length=1)
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str = ""
    doi: str = ""
    arxiv_id: str = ""
    s2_paper_id: str = ""
    openalex_id: str = ""
    abstract: str = ""
    tldr: str = ""
    citation_count: int = 0
    url: str = ""
    open_access: bool = False
    pdf_urls: list[str] = Field(default_factory=list)
    pdf_status: DiscoverPdfStatus = "paywall"
    sources: list[str] = Field(default_factory=list)
    in_library: bool = False
    library_paper_id: str | None = None
    relevance_score: float | None = None
    why_relevant: str = ""
    match_type: str | None = None
    reason_kind: str | None = None


class DiscoverSearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=1000)
    mode: Literal["ai", "keyword", "direct"] = "ai"
    project_id: str | None = None
    sources: list[DiscoverSource] = Field(
        default_factory=lambda: ["openalex", "semantic_scholar", "arxiv"]
    )
    year_from: int | None = None
    year_to: int | None = None
    open_access_only: bool = False
    sort: Literal["relevance", "citations", "recent"] = "relevance"
    limit: int = Field(20, ge=1, le=50)
    rerank: bool = True
    language: str | None = None
    force_refresh: bool = False


class DiscoverGraphRequest(BaseModel):
    paper_ref: str = ""
    library_paper_id: str | None = None
    title: str = ""
    relation: Literal["citations", "references", "related"] = "citations"
    project_id: str | None = None
    limit: int = Field(20, ge=1, le=50)
    force_refresh: bool = False


class DiscoverSynthesizeRequest(BaseModel):
    query: str = Field("", max_length=1000)
    candidates: list[dict[str, Any]] = Field(default_factory=list)
    language: str | None = None


class ImportDiscoverRequest(BaseModel):
    candidate: DiscoverCandidate


@router.post("/discover/search")
async def discover_search(
    payload: DiscoverSearchRequest,
    repo: Repository = Depends(get_repo),
    rag: HybridRAGEngine = Depends(get_rag),
) -> dict[str, Any]:
    lang, _ = _resolve_lang(repo, explicit=payload.language)
    llm_router = _make_router(repo)
    try:
        return await discover_search_papers(
            repo,
            llm_router,
            query=payload.query,
            mode=payload.mode,
            project_id=payload.project_id,
            sources=list(payload.sources),
            year_from=payload.year_from,
            year_to=payload.year_to,
            open_access_only=payload.open_access_only,
            sort=payload.sort,
            limit=payload.limit,
            rerank=payload.rerank,
            language=lang,
            force_refresh=payload.force_refresh,
            rag=rag,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/discover/recommendations")
async def discover_recommendations(
    project_id: str | None = None,
    language: str | None = None,
    limit: int = Query(12, ge=1, le=30),
    force_refresh: bool = False,
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    lang, _ = _resolve_lang(repo, explicit=language)
    llm_router = _make_router(repo)
    try:
        return await discover_recommend_for_project(
            repo,
            llm_router,
            project_id=project_id,
            language=lang,
            limit=limit,
            force_refresh=force_refresh,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/discover/graph")
async def discover_graph(
    payload: DiscoverGraphRequest,
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    try:
        return await discover_explore_graph(
            repo,
            paper_ref=payload.paper_ref,
            library_paper_id=payload.library_paper_id,
            title=payload.title,
            relation=payload.relation,
            project_id=payload.project_id,
            limit=payload.limit,
            force_refresh=payload.force_refresh,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/discover/synthesize")
async def discover_synthesize(
    payload: DiscoverSynthesizeRequest,
    repo: Repository = Depends(get_repo),
) -> dict[str, Any]:
    lang, _ = _resolve_lang(repo, explicit=payload.language)
    llm_router = _make_router(repo)
    return await synthesize_discover_results(
        llm_router,
        user_query=payload.query,
        candidates=payload.candidates[:20],
        language=lang,
    )


@router.post("/projects/{project_id}/papers/import-discover")
async def import_discover_paper(
    project_id: str,
    payload: ImportDiscoverRequest,
    repo: Repository = Depends(get_repo),
    rag: HybridRAGEngine = Depends(get_rag),
) -> dict[str, Any]:
    project = repo.get_project(project_id)
    if not project:
        raise HTTPException(status_code=404, detail="Project not found")
    return await discover_import_candidate(
        repo,
        rag,
        project_id,
        payload.candidate.model_dump(),
        llm_router_factory=lambda r, pid: _make_router(r, pid),
        lang_resolver=lambda r: _resolve_lang(r),
        papers_dir_fn=_papers_dir,
        extract_metadata_fn=_extract_metadata,
        index_paper_fn=_index_paper,
        create_fallback_pdf_fn=_create_fallback_pdf,
        metadata_only_tag=METADATA_ONLY_TAG,
        placeholder_note=_PLACEHOLDER_NOTE,
    )
