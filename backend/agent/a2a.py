from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sse_starlette.sse import EventSourceResponse

from backend import __version__
from backend.agent.auth import (
    ALL_LOCAL_SCOPES,
    AgentActionError,
    resolve_principal_from_headers,
    use_principal,
)
from backend.agent.runs import format_sse_event, get_run_engine
from backend.config import settings
from backend.db.database import Database, get_db
from backend.db.models import AgentRunCreate, AgentRunKind, AgentRunOut
from backend.db.repositories import Repository

a2a_router = APIRouter(tags=["a2a"])

_SKILL_TO_KIND: dict[str, AgentRunKind] = {
    "literature_survey": "literature_survey",
    "batch_ingest": "batch_ingest",
    "paper_deep_analysis": "paper_deep_analysis",
    "sota_synthesis": "sota_synthesis",
    "claim_verification": "claim_verification",
    "algorithm_spec": "algorithm_spec",
    "citation_snowballing": "literature_survey",
}

_STATUS_TO_A2A = {
    "queued": "submitted",
    "running": "working",
    "paused_for_approval": "input-required",
    "completed": "completed",
    "failed": "failed",
    "cancelled": "canceled",
}


class A2ATaskCreate(BaseModel):
    skill: str = Field(..., min_length=1)
    goal: str = Field("", max_length=2000)
    input: dict[str, Any] = Field(default_factory=dict)
    project_id: str = ""
    paper_id: str = ""
    budget_usd_limit: float = Field(1.0, ge=0.0, le=100.0)
    requires_approval: bool = False
    wait: bool = False


def _task_envelope(run: AgentRunOut) -> dict[str, Any]:
    return {
        "id": run.id,
        "kind": run.kind,
        "status": {
            "state": _STATUS_TO_A2A.get(run.status, run.status),
            "raw_state": run.status,
            "message": run.approval_prompt or run.error_message or run.goal,
            "timestamp": run.updated_at or run.created_at,
        },
        "artifacts": [{"name": run.kind, "parts": [{"type": "data", "data": run.result}]}]
        if run.result
        else [],
        "metadata": {
            "actor_name": run.actor_name,
            "project_id": run.project_id,
            "paper_id": run.paper_id,
            "budget_usd_limit": run.budget_usd_limit,
            "budget_usd_spent": run.budget_usd_spent,
        },
    }


def _agent_card(repo: Repository) -> dict[str, Any]:
    sec = repo.get_all_settings().get("agent_security") or {}
    base = f"http://{settings.host}:{settings.port}"
    return {
        "name": "Folia Research Agent",
        "description": "Local-first scientific research IDE exposing grounded RAG, academic discovery, citation snowballing, claim verification, SOTA synthesis, and Paper-to-Code algorithm specs.",
        "url": f"{base}/a2a/tasks",
        "version": __version__,
        "protocol": "a2a-1.0",
        "capabilities": {
            "streaming": True,
            "pushNotifications": False,
            "humanApprovalCheckpoints": True,
        },
        "authentication": {
            "schemes": ["bearer"] if sec.get("require_token_for_a2a") else ["none", "bearer"],
            "required": bool(sec.get("require_token_for_a2a", False)),
        },
        "mcpEndpoint": f"{base}/mcp",
        "skills": [
            {
                "id": "literature_survey",
                "name": "Literature Survey",
                "description": "Search OpenAlex, Semantic Scholar, and arXiv, deduplicate results, optionally import OA PDFs and build a SOTA matrix.",
            },
            {
                "id": "claim_verification",
                "name": "Claim Verification",
                "description": "Audit a scientific claim against indexed papers returning verdict and verbatim page-level evidence.",
            },
            {
                "id": "algorithm_spec",
                "name": "Paper-to-Code Algorithm Spec",
                "description": "Extract equations, pseudocode steps, hyperparameters, baselines, Python skeleton, and validation tests from a paper.",
            },
            {
                "id": "sota_synthesis",
                "name": "SOTA Synthesis",
                "description": "Compare papers inside a project as a structured matrix.",
            },
            {
                "id": "paper_deep_analysis",
                "name": "Paper Deep Analysis",
                "description": "Produce a Studio Reviewer 2 audit or deep analysis artifact for a single paper.",
            },
            {
                "id": "batch_ingest",
                "name": "Batch Paper Ingest",
                "description": "Import a batch of DOIs, arXiv IDs, or local PDFs into a project.",
            },
        ],
    }


def _check_a2a_auth(repo: Repository, request: Request) -> Any:
    sec = repo.get_all_settings().get("agent_security") or {}
    require_tok = bool(sec.get("require_token_for_a2a", False))
    try:
        return resolve_principal_from_headers(
            repo,
            request.headers,
            default_local_name="a2a-peer",
            require_token=require_tok,
        )
    except AgentActionError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.to_envelope()) from exc


@a2a_router.get("/.well-known/agent.json")
@a2a_router.get("/api/a2a/agent-card")
async def get_agent_card(db: Database = Depends(get_db)) -> dict[str, Any]:
    return _agent_card(Repository(db))


@a2a_router.post("/a2a/tasks")
@a2a_router.post("/api/a2a/tasks")
async def create_a2a_task(
    payload: A2ATaskCreate,
    request: Request,
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    repo = Repository(db)
    principal = _check_a2a_auth(repo, request)
    kind = _SKILL_TO_KIND.get(payload.skill)
    if not kind:
        raise HTTPException(
            status_code=400,
            detail={
                "ok": False,
                "error": {
                    "code": "UNKNOWN_SKILL",
                    "message": f"Skill '{payload.skill}' is not supported.",
                    "suggested_fix": f"Use one of: {', '.join(sorted(_SKILL_TO_KIND))}.",
                },
            },
        )
    goal = payload.goal.strip() or str(payload.input.get("goal") or payload.input.get("query") or payload.input.get("claim") or payload.skill)
    engine = get_run_engine(db)
    with use_principal(principal):
        scopes = principal.scopes if principal.token_id else ALL_LOCAL_SCOPES
        run = engine.start_run(
            AgentRunCreate(
                kind=kind,
                goal=goal,
                project_id=payload.project_id or str(payload.input.get("project_id") or ""),
                paper_id=payload.paper_id or str(payload.input.get("paper_id") or ""),
                actor_name=principal.name,
                requires_approval=payload.requires_approval,
                budget_usd_limit=payload.budget_usd_limit,
                params=payload.input,
            ),
            principal_scopes=scopes,
        )
    if payload.wait:
        run = await engine.wait_for_run(run.id, timeout=30.0) or run
    return _task_envelope(run)


@a2a_router.get("/a2a/tasks/{task_id}")
@a2a_router.get("/api/a2a/tasks/{task_id}")
async def get_a2a_task(
    task_id: str,
    request: Request,
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    repo = Repository(db)
    _check_a2a_auth(repo, request)
    run = repo.get_agent_run(task_id)
    if not run:
        raise HTTPException(status_code=404, detail="A2A task not found")
    return _task_envelope(run)


@a2a_router.get("/a2a/tasks/{task_id}/events")
@a2a_router.get("/api/a2a/tasks/{task_id}/events")
async def stream_a2a_task_events(
    task_id: str,
    request: Request,
    db: Database = Depends(get_db),
) -> EventSourceResponse:
    repo = Repository(db)
    _check_a2a_auth(repo, request)
    if not repo.get_agent_run(task_id):
        raise HTTPException(status_code=404, detail="A2A task not found")
    engine = get_run_engine(db)

    async def event_gen():
        async for ev in engine.subscribe(task_id):
            yield format_sse_event(ev)

    return EventSourceResponse(event_gen())


@a2a_router.post("/a2a/tasks/{task_id}/cancel")
@a2a_router.post("/api/a2a/tasks/{task_id}/cancel")
async def cancel_a2a_task(
    task_id: str,
    request: Request,
    db: Database = Depends(get_db),
) -> dict[str, Any]:
    repo = Repository(db)
    _check_a2a_auth(repo, request)
    run = get_run_engine(db).cancel_run(task_id)
    if not run:
        raise HTTPException(status_code=404, detail="A2A task not found")
    return _task_envelope(run)
