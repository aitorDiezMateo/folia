from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sse_starlette.sse import EventSourceResponse

from backend.agent.auth import (
    ALL_LOCAL_SCOPES,
    AgentActionError,
    current_principal,
    generate_token,
    require_scope,
)
from backend.agent.runs import format_sse_event, get_run_engine
from backend.db.database import Database, get_db
from backend.db.models import (
    AgentAuditOut,
    AgentRunCreate,
    AgentRunOut,
    AgentTokenCreate,
    AgentTokenOut,
    LiteratureWatcherCreate,
    LiteratureWatcherOut,
    LiteratureWatcherUpdate,
)
from backend.db.repositories import Repository

agent_router = APIRouter(prefix="/api/agent", tags=["agents"])


def _repo(db: Database = Depends(get_db)) -> Repository:
    return Repository(db)


class ReviewDecisionRequest(BaseModel):
    decision: Literal["accept", "reject"]


# ---------- Agent Tokens ----------
@agent_router.get("/tokens", response_model=list[AgentTokenOut])
async def list_tokens(repo: Repository = Depends(_repo)) -> list[AgentTokenOut]:
    return repo.list_agent_tokens()


@agent_router.post("/tokens")
async def create_token(
    payload: AgentTokenCreate, repo: Repository = Depends(_repo)
) -> dict[str, Any]:
    raw, prefix, digest = generate_token()
    tok = repo.create_agent_token(
        name=payload.name,
        token_prefix=prefix,
        token_hash=digest,
        scopes=list(payload.scopes),
        daily_budget_usd=payload.daily_budget_usd,
    )
    return {**tok.model_dump(), "token": raw}


@agent_router.delete("/tokens/{token_id}")
async def revoke_token(token_id: str, repo: Repository = Depends(_repo)) -> dict[str, bool]:
    if not repo.revoke_agent_token(token_id):
        raise HTTPException(status_code=404, detail="Active token not found")
    return {"revoked": True}


# ---------- Audit Log & Human-in-the-loop Reviews ----------
@agent_router.get("/audit", response_model=list[AgentAuditOut])
async def list_audit(
    limit: int = Query(100, ge=1, le=500),
    actor_name: str | None = None,
    run_id: str | None = None,
    repo: Repository = Depends(_repo),
) -> list[AgentAuditOut]:
    return repo.list_agent_audit(limit=limit, actor_name=actor_name, run_id=run_id)


@agent_router.get("/pending-reviews")
async def list_pending_reviews(repo: Repository = Depends(_repo)) -> dict[str, Any]:
    items = repo.list_pending_agent_reviews()
    return {"count": len(items), "items": items}


@agent_router.post("/reviews/{target_type}/{target_id}")
async def review_contribution(
    target_type: Literal["living_block", "studio_artifact"],
    target_id: str,
    payload: ReviewDecisionRequest,
    repo: Repository = Depends(_repo),
) -> dict[str, Any]:
    if target_type == "living_block":
        res = repo.review_living_block(target_id, payload.decision)
    else:
        res = repo.review_studio_artifact(target_id, payload.decision)
    if not res:
        raise HTTPException(status_code=404, detail=f"{target_type} not found")
    repo.record_agent_audit(
        actor_type="human",
        actor_name="local-ui",
        action=f"review_{payload.decision}",
        target_type=target_type,
        target_id=target_id,
        summary=f"Human {payload.decision}ed {target_type}",
    )
    return res


# ---------- Autonomous Headless Runs ----------
@agent_router.get("/runs", response_model=list[AgentRunOut])
async def list_runs(
    status: str | None = None,
    limit: int = Query(50, ge=1, le=200),
    repo: Repository = Depends(_repo),
) -> list[AgentRunOut]:
    return repo.list_agent_runs(status=status, limit=limit)


@agent_router.post("/runs", response_model=AgentRunOut)
async def create_run(
    payload: AgentRunCreate,
    db: Database = Depends(get_db),
) -> AgentRunOut:
    try:
        principal = require_scope("write" if payload.kind in ("batch_ingest", "paper_deep_analysis", "algorithm_spec") else "discover")
    except AgentActionError as exc:
        raise HTTPException(status_code=exc.http_status, detail=exc.to_envelope()) from exc
    engine = get_run_engine(db)
    scopes = principal.scopes if principal.actor_type == "agent" else ALL_LOCAL_SCOPES
    return engine.start_run(payload, principal_scopes=scopes)


@agent_router.get("/runs/{run_id}", response_model=AgentRunOut)
async def get_run(run_id: str, repo: Repository = Depends(_repo)) -> AgentRunOut:
    run = repo.get_agent_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    return run


@agent_router.get("/runs/{run_id}/events")
async def stream_run_events(
    run_id: str,
    after_seq: int = Query(0, ge=0),
    db: Database = Depends(get_db),
) -> EventSourceResponse:
    repo = Repository(db)
    if not repo.get_agent_run(run_id):
        raise HTTPException(status_code=404, detail="Agent run not found")
    engine = get_run_engine(db)

    async def event_gen():
        async for ev in engine.subscribe(run_id, after_seq=after_seq):
            yield format_sse_event(ev)

    return EventSourceResponse(event_gen())


@agent_router.post("/runs/{run_id}/approve", response_model=AgentRunOut)
async def approve_run(run_id: str, db: Database = Depends(get_db)) -> AgentRunOut:
    engine = get_run_engine(db)
    run = engine.approve_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    return run


@agent_router.post("/runs/{run_id}/cancel", response_model=AgentRunOut)
async def cancel_run(run_id: str, db: Database = Depends(get_db)) -> AgentRunOut:
    engine = get_run_engine(db)
    run = engine.cancel_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Agent run not found")
    return run


# ---------- Literature Watchers ----------
@agent_router.get("/watchers", response_model=list[LiteratureWatcherOut])
async def list_watchers(
    project_id: str | None = None, repo: Repository = Depends(_repo)
) -> list[LiteratureWatcherOut]:
    return repo.list_watchers(project_id=project_id)


@agent_router.post("/watchers", response_model=LiteratureWatcherOut)
async def create_watcher(
    payload: LiteratureWatcherCreate, repo: Repository = Depends(_repo)
) -> LiteratureWatcherOut:
    if not repo.get_project(payload.project_id):
        raise HTTPException(status_code=404, detail="Project not found")
    return repo.create_watcher(payload)


@agent_router.patch("/watchers/{watcher_id}", response_model=LiteratureWatcherOut)
async def update_watcher(
    watcher_id: str,
    payload: LiteratureWatcherUpdate,
    repo: Repository = Depends(_repo),
) -> LiteratureWatcherOut:
    updated = repo.update_watcher(watcher_id, payload)
    if not updated:
        raise HTTPException(status_code=404, detail="Watcher not found")
    return updated


@agent_router.delete("/watchers/{watcher_id}")
async def delete_watcher(watcher_id: str, repo: Repository = Depends(_repo)) -> dict[str, bool]:
    if not repo.delete_watcher(watcher_id):
        raise HTTPException(status_code=404, detail="Watcher not found")
    return {"deleted": True}


@agent_router.post("/watchers/{watcher_id}/run", response_model=AgentRunOut)
async def trigger_watcher(
    watcher_id: str, db: Database = Depends(get_db)
) -> AgentRunOut:
    repo = Repository(db)
    watcher = repo.get_watcher(watcher_id)
    if not watcher:
        raise HTTPException(status_code=404, detail="Watcher not found")
    principal = current_principal()
    engine = get_run_engine(db)
    return engine.start_run(
        AgentRunCreate(
            kind="watcher_sweep",
            goal=f"Watcher sweep: {watcher.name} ({watcher.query})",
            project_id=watcher.project_id,
            actor_name=principal.name if principal else "folia-watcher",
            params={"watcher_id": watcher.id},
        )
    )
