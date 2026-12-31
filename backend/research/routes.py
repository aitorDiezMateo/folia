"""REST endpoints of the research tools: evidence, references, alerts, review log and tables."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from backend.agent.auth import AgentActionError
from backend.api.routes import _make_router, get_rag, get_repo
from backend.db.repositories import Repository
from backend.llm.providers import BudgetExceededError
from backend.rag.engine import HybridRAGEngine
from backend.research import alerts, evidence, extraction, reading, references, review_log

research_router = APIRouter(prefix="/api", tags=["research"])


def _http(exc: AgentActionError) -> HTTPException:
    return HTTPException(status_code=exc.http_status, detail=exc.to_envelope())


class _Guard:
    """Turns the services' own errors into HTTP answers."""

    def __enter__(self) -> None:
        return None

    def __exit__(self, _type: Any, exc: BaseException | None, _tb: Any) -> bool:
        if isinstance(exc, AgentActionError):
            raise _http(exc) from exc
        if isinstance(exc, BudgetExceededError):
            raise HTTPException(status_code=402, detail=str(exc)) from exc
        return False


# ---------- Evidence and references ----------
class EvidenceRequest(BaseModel):
    claim: str = Field(..., min_length=3, max_length=2000)
    counter_claim: str = Field("", max_length=2000)
    project_id: str | None = None
    paper_ids: list[str] | None = Field(None, max_length=50)
    top_k: int = Field(6, ge=1, le=20)


@research_router.post("/evidence")
async def post_evidence(
    payload: EvidenceRequest, repo: Repository = Depends(get_repo), rag: HybridRAGEngine = Depends(get_rag)
) -> dict[str, Any]:
    with _Guard():
        return await evidence.find_evidence(repo, rag, **payload.model_dump())


class QuoteCheck(BaseModel):
    paper_id: str
    quote: str = Field(..., max_length=4000)
    page: int | None = None


class QuotesRequest(BaseModel):
    quotes: list[QuoteCheck] = Field(..., min_length=1, max_length=50)


@research_router.post("/quotes/check")
async def post_quotes(
    payload: QuotesRequest, repo: Repository = Depends(get_repo), rag: HybridRAGEngine = Depends(get_rag)
) -> dict[str, Any]:
    return {"results": await evidence.check_quotes(repo, rag, [q.model_dump() for q in payload.quotes])}


class ReferencesRequest(BaseModel):
    bibtex: str = Field("", max_length=1_000_000)
    references: list[str] = Field(default_factory=list, max_length=500)
    paper_id: str = ""
    offset: int = Field(0, ge=0)


@research_router.post("/references/check")
async def post_references(payload: ReferencesRequest, repo: Repository = Depends(get_repo)) -> dict[str, Any]:
    with _Guard():
        return await references.check_references(repo, **payload.model_dump())


# ---------- Alerts ----------
@research_router.get("/alerts")
async def get_alerts(
    project_id: str | None = None, paper_id: str | None = None, repo: Repository = Depends(get_repo)
) -> list[dict[str, Any]]:
    return alerts.list_alerts(repo, project_id=project_id, paper_id=paper_id)


class AlertCheckRequest(BaseModel):
    project_id: str | None = None
    paper_id: str | None = None


@research_router.post("/alerts/check")
async def post_alert_check(
    payload: AlertCheckRequest, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    if payload.paper_id:
        paper = repo.get_paper(payload.paper_id)
        papers = [paper] if paper else []
    else:
        papers = repo.list_papers(project_id=payload.project_id)
    papers = [p for p in papers if p.doi or p.arxiv_id]
    created = await alerts.check_papers(repo, papers[:100])
    return {
        "checked": min(len(papers), 100),
        "created": created,
        "alerts": alerts.list_alerts(repo, project_id=payload.project_id, paper_id=payload.paper_id),
    }


@research_router.post("/alerts/{alert_id}/dismiss")
async def post_alert_dismiss(alert_id: str, repo: Repository = Depends(get_repo)) -> dict[str, bool]:
    if not alerts.dismiss_alert(repo, alert_id):
        raise HTTPException(status_code=404, detail="Alert not found")
    return {"dismissed": True}


# ---------- What the user is reading ----------
class ReadingContextRequest(BaseModel):
    paper_id: str = ""
    project_id: str = ""
    page: int | None = None
    section_key: str = Field("", max_length=300)
    selected_text: str = Field("", max_length=20000)
    view: str = Field("", max_length=60)


@research_router.post("/reading-context", status_code=204)
async def post_reading_context(payload: ReadingContextRequest, repo: Repository = Depends(get_repo)) -> Response:
    if payload.paper_id and (repo.get_all_settings().get("agent_security") or {}).get("share_reading_context", True):
        reading.save_context(repo, payload.model_dump())
    else:
        reading.clear_context(repo)
    return Response(status_code=204)


@research_router.get("/reading-context")
async def get_reading_context(repo: Repository = Depends(get_repo)) -> dict[str, Any]:
    return reading.get_context(repo)


# ---------- Review log ----------
class SearchRecord(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    params: dict[str, Any] = Field(default_factory=dict)
    source_status: dict[str, dict[str, Any]] = Field(default_factory=dict)
    candidates: list[dict[str, Any]] = Field(default_factory=list, max_length=100)


class DecisionRequest(BaseModel):
    title: str = Field("", max_length=1000)
    identifier: str = Field("", max_length=300)
    year: int | None = None
    decision: Literal["include", "exclude", "maybe"]
    reason: str = Field("", max_length=2000)
    stage: Literal["title", "abstract", "full_text"] = "abstract"


@research_router.get("/projects/{project_id}/review")
async def get_review(project_id: str, repo: Repository = Depends(get_repo)) -> dict[str, Any]:
    with _Guard():
        review_log.require_project(repo, project_id)
        return review_log.get_log(repo, project_id)


@research_router.post("/projects/{project_id}/review/searches")
async def post_review_search(
    project_id: str, payload: SearchRecord, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    with _Guard():
        review_log.require_project(repo, project_id)
        return review_log.record_search(repo, project_id, **payload.model_dump())


@research_router.post("/projects/{project_id}/review/searches/{search_id}/repeat")
async def post_review_repeat(
    project_id: str, search_id: str, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    with _Guard():
        return await review_log.repeat_search(
            repo, _make_router(repo, operation="review_repeat"), project_id, search_id
        )


@research_router.put("/projects/{project_id}/review/decisions")
async def put_review_decision(
    project_id: str, payload: DecisionRequest, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    with _Guard():
        review_log.require_project(repo, project_id)
        return review_log.record_decision(repo, project_id, **payload.model_dump())


@research_router.delete("/projects/{project_id}/review/decisions")
async def delete_review_decision(
    project_id: str, key: str = Query(..., min_length=1), repo: Repository = Depends(get_repo)
) -> dict[str, bool]:
    return {"deleted": review_log.delete_decision(repo, project_id, key)}


@research_router.get("/projects/{project_id}/review/export", response_class=PlainTextResponse)
async def get_review_export(
    project_id: str, format: Literal["markdown", "csv"] = "markdown", repo: Repository = Depends(get_repo)
) -> str:
    with _Guard():
        review_log.require_project(repo, project_id)
        return review_log.export_log(repo, project_id, format)


# ---------- Extraction tables ----------
class Column(BaseModel):
    label: str = Field(..., min_length=1, max_length=80)
    question: str = Field("", max_length=400)


class TableCreate(BaseModel):
    title: str = Field("", max_length=160)
    columns: list[Column] | None = Field(None, max_length=extraction.MAX_COLUMNS)
    paper_ids: list[str] | None = None
    language: str = "en"


class TableUpdate(BaseModel):
    title: str | None = Field(None, max_length=160)
    add_columns: list[Column] | None = None
    remove_column: str | None = None
    paper_ids: list[str] | None = None


class Cell(BaseModel):
    paper_id: str
    column: str
    value: str = Field("", max_length=1000)
    quote: str = Field("", max_length=2000)


class CellsRequest(BaseModel):
    cells: list[Cell] = Field(..., min_length=1, max_length=200)


class AutofillRequest(BaseModel):
    paper_id: str | None = None
    language: str = "en"


@research_router.get("/projects/{project_id}/tables")
async def get_tables(project_id: str, repo: Repository = Depends(get_repo)) -> list[dict[str, Any]]:
    return extraction.list_tables(repo, project_id)


@research_router.post("/projects/{project_id}/tables")
async def post_table(
    project_id: str, payload: TableCreate, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    with _Guard():
        return extraction.create_table(repo, project_id, **payload.model_dump())


@research_router.get("/tables/{table_id}")
async def get_table(table_id: str, repo: Repository = Depends(get_repo)) -> dict[str, Any]:
    with _Guard():
        return extraction.get_table(repo, table_id)


@research_router.patch("/tables/{table_id}")
async def patch_table(
    table_id: str, payload: TableUpdate, repo: Repository = Depends(get_repo)
) -> dict[str, Any]:
    with _Guard():
        return extraction.update_table(repo, table_id, **payload.model_dump())


@research_router.delete("/tables/{table_id}")
async def delete_table(table_id: str, repo: Repository = Depends(get_repo)) -> dict[str, bool]:
    return {"deleted": extraction.delete_table(repo, table_id)}


@research_router.put("/tables/{table_id}/cells")
async def put_cells(table_id: str, payload: CellsRequest, repo: Repository = Depends(get_repo)) -> dict[str, Any]:
    with _Guard():
        return extraction.fill_cells(repo, table_id, [c.model_dump() for c in payload.cells])


@research_router.post("/tables/{table_id}/autofill")
async def post_autofill(
    table_id: str,
    payload: AutofillRequest,
    repo: Repository = Depends(get_repo),
    rag: HybridRAGEngine = Depends(get_rag),
) -> dict[str, Any]:
    with _Guard():
        return await extraction.fill_with_model(
            repo,
            rag,
            _make_router(repo, operation="extraction_table"),
            table_id,
            paper_id=payload.paper_id,
            language=payload.language,
        )


@research_router.get("/tables/{table_id}/export", response_class=PlainTextResponse)
async def get_table_export(
    table_id: str, format: Literal["markdown", "csv"] = "markdown", repo: Repository = Depends(get_repo)
) -> str:
    with _Guard():
        return extraction.export_table(repo, table_id, format)
