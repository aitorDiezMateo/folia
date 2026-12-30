from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

from backend.agent.auth import (
    ALL_LOCAL_SCOPES,
    AgentPrincipal,
    current_principal,
    make_agent_router,
    require_human,
    require_scope,
    use_principal,
)
from backend.agent.service import (
    create_or_refine_studio_artifact,
    discover_literature_compact,
    get_paper_outline,
    import_paper_smart,
)
from backend.db.database import Database
from backend.db.models import AgentEventOut, AgentRunCreate, AgentRunOut
from backend.db.repositories import Repository
from backend.llm.providers import BudgetExceededError
from backend.rag.engine import HybridRAGEngine
from backend.research.evidence import find_evidence
from backend.research.extraction import compare

logger = logging.getLogger(__name__)


class AgentRunEngine:
    """Persistent headless job engine backed by SQLite (`agent_runs` + `agent_events`)."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self._tasks: dict[str, asyncio.Task[None]] = {}
        self._subscribers: dict[str, set[asyncio.Queue[AgentEventOut | None]]] = {}
        self._sem = asyncio.Semaphore(2)

    def _emit(
        self,
        repo: Repository,
        run_id: str,
        event_type: str,
        message: str = "",
        data: dict[str, Any] | None = None,
    ) -> AgentEventOut:
        ev = repo.append_agent_event(run_id, event_type, message, data)
        for q in list(self._subscribers.get(run_id, ())):
            try:
                q.put_nowait(ev)
            except asyncio.QueueFull:
                pass
        return ev

    def _close_subscribers(self, run_id: str) -> None:
        for q in list(self._subscribers.get(run_id, ())):
            try:
                q.put_nowait(None)
            except asyncio.QueueFull:
                pass

    async def subscribe(self, run_id: str, after_seq: int = 0) -> AsyncIterator[AgentEventOut]:
        repo = Repository(self.db)
        q: asyncio.Queue[AgentEventOut | None] = asyncio.Queue(maxsize=200)
        self._subscribers.setdefault(run_id, set()).add(q)
        seen_seq = after_seq
        try:
            for ev in repo.list_agent_events(run_id, after_seq=after_seq):
                seen_seq = max(seen_seq, ev.seq)
                yield ev
            run = repo.get_agent_run(run_id)
            if not run or run.status in ("completed", "failed", "cancelled"):
                return
            while True:
                try:
                    item = await asyncio.wait_for(q.get(), timeout=15.0)
                except TimeoutError:
                    current = repo.get_agent_run(run_id)
                    if not current or current.status in ("completed", "failed", "cancelled"):
                        return
                    continue
                if item is None:
                    return
                if item.seq > seen_seq:
                    seen_seq = item.seq
                    yield item
        finally:
            subs = self._subscribers.get(run_id)
            if subs:
                subs.discard(q)
                if not subs:
                    self._subscribers.pop(run_id, None)

    def start_run(self, payload: AgentRunCreate) -> AgentRunOut:
        """Starts a run that can do what its caller can: an agent never gains permissions this way."""
        repo = Repository(self.db)
        caller = current_principal()
        agent = caller if caller is not None and caller.actor_type == "agent" else None
        scopes = agent.scopes if agent else ALL_LOCAL_SCOPES
        run = repo.create_agent_run(
            kind=payload.kind,
            goal=payload.goal,
            project_id=payload.project_id,
            paper_id=payload.paper_id,
            actor_name=agent.name if agent else payload.actor_name,
            requires_approval=payload.requires_approval,
            budget_usd_limit=payload.budget_usd_limit,
            params=payload.params,
            scopes=sorted(scopes) if agent else None,
        )
        self._emit(repo, run.id, "queued", f"Queued {run.kind}: {run.goal[:120]}")
        self._spawn(run.id, approved=False, scopes=scopes)
        return run

    def approve_run(self, run_id: str) -> AgentRunOut | None:
        """The user lets a paused run add to the library. It still cannot spend unless it could."""
        require_human("approve a run")
        repo = Repository(self.db)
        run = repo.get_agent_run(run_id)
        if not run:
            return None
        if run.status != "paused_for_approval":
            return run
        updated = repo.update_agent_run(run_id, status="queued", approval_prompt="")
        self._emit(repo, run_id, "approved", "Human approved run continuation.")
        scopes = ALL_LOCAL_SCOPES if run.scopes is None else frozenset(run.scopes) | {"write"}
        self._spawn(run_id, approved=True, scopes=scopes)
        return updated

    def cancel_run(self, run_id: str) -> AgentRunOut | None:
        repo = Repository(self.db)
        run = repo.get_agent_run(run_id)
        if not run:
            return None
        task = self._tasks.pop(run_id, None)
        if task and not task.done():
            task.cancel()
        if run.status in ("completed", "failed", "cancelled"):
            return run
        updated = repo.update_agent_run(run_id, status="cancelled", mark_finished=True)
        self._emit(repo, run_id, "cancelled", "Run cancelled.")
        self._close_subscribers(run_id)
        return updated

    def _spawn(self, run_id: str, *, approved: bool, scopes: frozenset[str]) -> None:
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        task = loop.create_task(self._execute(run_id, approved=approved, scopes=scopes))
        self._tasks[run_id] = task

    async def wait_for_run(self, run_id: str, timeout: float = 30.0) -> AgentRunOut | None:
        task = self._tasks.get(run_id)
        if task and not task.done():
            try:
                await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
            except TimeoutError:
                pass
        return Repository(self.db).get_agent_run(run_id)

    async def _execute(self, run_id: str, *, approved: bool, scopes: frozenset[str]) -> None:
        repo = Repository(self.db)
        rag = HybridRAGEngine(self.db, repo)
        run = repo.get_agent_run(run_id)
        if not run or run.status == "cancelled":
            return

        async with self._sem:
            current = repo.get_agent_run(run_id)
            if not current or current.status == "cancelled":
                return
            repo.update_agent_run(run_id, status="running", mark_started=True)
            self._emit(repo, run_id, "started", f"Running {run.kind}")

            principal = AgentPrincipal(
                actor_type="agent",
                name=run.actor_name or "folia-agent",
                scopes=scopes,
                run_id=run_id,
            )
            try:
                with use_principal(principal):
                    llm_router = make_agent_router(
                        repo,
                        paper_id=run.paper_id,
                        operation=f"run_{run.kind}",
                        run_id=run_id,
                        budget_usd_limit=run.budget_usd_limit,
                    )
                    outcome = await self._dispatch_kind(repo, rag, llm_router, run, approved=approved)
                spent = repo.get_run_spend(run_id)
                if outcome.get("__pause__"):
                    repo.update_agent_run(
                        run_id,
                        status="paused_for_approval",
                        approval_prompt=str(outcome.get("approval_prompt") or "Approve to continue."),
                        checkpoint=outcome.get("checkpoint") or {},
                        budget_usd_spent=spent,
                    )
                    self._emit(
                        repo,
                        run_id,
                        "paused_for_approval",
                        str(outcome.get("approval_prompt") or "Paused for approval."),
                        data=outcome.get("checkpoint") or {},
                    )
                    return
                repo.update_agent_run(
                    run_id,
                    status="completed",
                    result=outcome,
                    budget_usd_spent=spent,
                    mark_finished=True,
                )
                self._emit(repo, run_id, "completed", f"Finished {run.kind}", {"budget_usd_spent": spent})
                repo.record_agent_audit(
                    actor_type="agent",
                    actor_name=run.actor_name,
                    run_id=run_id,
                    action=f"run_completed:{run.kind}",
                    target_type="agent_run",
                    target_id=run_id,
                    summary=run.goal[:160],
                    payload={"budget_usd_spent": spent},
                )
            except asyncio.CancelledError:
                repo.update_agent_run(
                    run_id,
                    status="cancelled",
                    budget_usd_spent=repo.get_run_spend(run_id),
                    mark_finished=True,
                )
                self._emit(repo, run_id, "cancelled", "Execution cancelled.")
            except BudgetExceededError as exc:
                spent = repo.get_run_spend(run_id)
                repo.update_agent_run(
                    run_id,
                    status="failed",
                    error_message=str(exc),
                    budget_usd_spent=spent,
                    mark_finished=True,
                )
                self._emit(repo, run_id, "budget_exceeded", str(exc), {"budget_usd_spent": spent})
            except Exception as exc:
                logger.exception("Agent run %s failed", run_id)
                spent = repo.get_run_spend(run_id)
                repo.update_agent_run(
                    run_id,
                    status="failed",
                    error_message=f"{type(exc).__name__}: {exc}",
                    budget_usd_spent=spent,
                    mark_finished=True,
                )
                self._emit(repo, run_id, "failed", f"{type(exc).__name__}: {exc}")
            finally:
                self._tasks.pop(run_id, None)
                self._close_subscribers(run_id)

    async def _dispatch_kind(
        self,
        repo: Repository,
        rag: HybridRAGEngine,
        llm_router: Any,
        run: AgentRunOut,
        *,
        approved: bool,
    ) -> dict[str, Any]:
        params = run.params or {}
        lang = str(params.get("language") or "en")

        if run.kind == "literature_survey":
            if not approved:
                self._emit(repo, run.id, "step", "Searching academic indexes...")
                found = await discover_literature_compact(
                    repo,
                    llm_router,
                    query=str(params.get("query") or run.goal),
                    mode=str(params.get("mode") or "keyword"),
                    year_from=params.get("year_from"),
                    year_to=params.get("year_to"),
                    open_access_only=bool(params.get("open_access_only", False)),
                    limit=int(params.get("limit") or 10),
                    project_id=run.project_id or None,
                )
                candidates = found.get("candidates") or []
                self._emit(repo, run.id, "step", f"Found {len(candidates)} candidate paper(s).")
                wants_import = int(params.get("max_import") or 0) > 0
                may_write = current_principal() is None or current_principal().has_scope("write")
                if candidates and (run.requires_approval or (wants_import and not may_write)):
                    return {
                        "__pause__": True,
                        "approval_prompt": f"Found {len(candidates)} candidate papers. Approve to continue import & synthesis.",
                        "checkpoint": {"candidates": candidates, "query": found.get("query")},
                    }
            else:
                candidates = (run.checkpoint or {}).get("candidates") or []

            imported: list[dict[str, Any]] = []
            max_import = int(params.get("max_import") or 0)
            if max_import > 0 and run.project_id:
                for cand in candidates[:max_import]:
                    ident = cand.get("identifier") or cand.get("doi") or cand.get("arxiv_id")
                    if not ident or cand.get("in_library"):
                        continue
                    self._emit(repo, run.id, "step", f"Importing {cand.get('title', ident)[:70]}")
                    try:
                        res = await import_paper_smart(
                            repo, rag, project_id=run.project_id, identifier=str(ident)
                        )
                        imported.append(res.get("paper") or {})
                    except Exception as exc:
                        self._emit(repo, run.id, "warning", f"Skipped {ident}: {exc}")

            sota: dict[str, Any] | None = None
            if params.get("synthesize_sota") and run.project_id and repo.list_papers(project_id=run.project_id):
                self._emit(repo, run.id, "step", "Building the comparison table...")
                sota = await compare(
                    repo, rag, llm_router, run.project_id, criteria=run.goal, language=lang
                )
            return {
                "query": str(params.get("query") or run.goal),
                "candidate_count": len(candidates),
                "candidates": candidates,
                "imported_count": len(imported),
                "imported_paper_ids": [p.get("id") for p in imported if p.get("id")],
                "sota": sota,
            }

        if run.kind == "batch_ingest":
            identifiers = list(params.get("identifiers") or [])
            if not run.project_id:
                raise ValueError("batch_ingest requires project_id")
            if not approved:
                require_scope("write")
            if run.requires_approval and not approved and identifiers:
                return {
                    "__pause__": True,
                    "approval_prompt": f"Approve batch ingestion of {len(identifiers)} item(s) into project.",
                    "checkpoint": {"identifiers": identifiers},
                }
            target_list = (run.checkpoint or {}).get("identifiers") or identifiers
            imported_ids: list[str] = []
            errors: list[dict[str, str]] = []
            for ident in target_list:
                self._emit(repo, run.id, "step", f"Ingesting {str(ident)[:80]}")
                try:
                    res = await import_paper_smart(
                        repo, rag, project_id=run.project_id, identifier=str(ident)
                    )
                    if (res.get("paper") or {}).get("id"):
                        imported_ids.append(res["paper"]["id"])
                except Exception as exc:
                    errors.append({"identifier": str(ident), "error": str(exc)})
            return {"imported_paper_ids": imported_ids, "errors": errors}

        if run.kind == "paper_deep_analysis":
            if not run.paper_id:
                raise ValueError("paper_deep_analysis requires paper_id")
            outline = get_paper_outline(repo, run.paper_id)
            self._emit(repo, run.id, "step", f"Loaded outline ({len(outline['sections'])} sections).")
            art = await create_or_refine_studio_artifact(
                repo,
                llm_router,
                paper_id=run.paper_id,
                kind=str(params.get("artifact_kind") or "reviewer2"),
                prompt=run.goal,
                language=lang,
            )
            self._emit(repo, run.id, "step", f"Created Studio artifact '{art['title']}'.")
            return {"paper_id": run.paper_id, "outline_sections": len(outline["sections"]), "artifact": art}

        if run.kind == "sota_synthesis":
            if not run.project_id:
                raise ValueError("sota_synthesis requires project_id")
            self._emit(repo, run.id, "step", "Comparing project papers...")
            return await compare(
                repo,
                rag,
                llm_router,
                run.project_id,
                paper_ids=params.get("paper_ids"),
                criteria=run.goal,
                language=lang,
            )

        if run.kind == "claim_verification":
            self._emit(repo, run.id, "step", "Looking for passages for and against the claim...")
            return await find_evidence(
                repo,
                rag,
                claim=str(params.get("claim") or run.goal),
                counter_claim=str(params.get("counter_claim") or ""),
                project_id=run.project_id or None,
                paper_ids=[run.paper_id] if run.paper_id else None,
                top_k=int(params.get("top_k") or 6),
            )

        if run.kind == "watcher_sweep":
            from backend.agent.watchers import run_watcher_sweep

            watcher_id = str(params.get("watcher_id") or "")
            watcher = repo.get_watcher(watcher_id)
            if not watcher:
                raise ValueError(f"Watcher '{watcher_id}' not found")
            return await run_watcher_sweep(
                repo,
                rag,
                llm_router,
                watcher,
                emit=lambda msg: self._emit(repo, run.id, "step", msg),
            )

        if run.kind == "algorithm_spec":
            from backend.agent.service import extract_algorithm_spec_for_paper

            if not run.paper_id:
                raise ValueError("algorithm_spec requires paper_id")
            self._emit(repo, run.id, "step", "Extracting Paper -> Code algorithm specification...")
            return await extract_algorithm_spec_for_paper(
                repo,
                llm_router,
                paper_id=run.paper_id,
                focus=str(params.get("focus") or run.goal),
                save_artifact=bool(params.get("save_artifact", True)),
                language=lang,
            )

        raise ValueError(f"Unsupported run kind: {run.kind}")


_engines: dict[str, AgentRunEngine] = {}


def get_run_engine(db: Database) -> AgentRunEngine:
    key = str(db.db_path)
    engine = _engines.get(key)
    if engine is None or engine.db is not db:
        engine = AgentRunEngine(db)
        _engines[key] = engine
    return engine


def format_sse_event(ev: AgentEventOut) -> dict[str, str]:
    return {"event": ev.event_type, "data": json.dumps(ev.model_dump(), ensure_ascii=False)}
