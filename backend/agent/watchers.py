from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable
from typing import Any

from backend.agent.service import (
    discover_literature_compact,
    import_paper_smart,
    snowball_literature_compact,
)
from backend.db.database import Database
from backend.db.models import AgentRunCreate, LiteratureWatcherOut
from backend.db.repositories import Repository
from backend.llm.providers import LLMRouter
from backend.rag.engine import HybridRAGEngine

logger = logging.getLogger(__name__)


async def run_watcher_sweep(
    repo: Repository,
    rag: HybridRAGEngine,
    llm_router: LLMRouter,
    watcher: LiteratureWatcherOut,
    *,
    emit: Callable[[str], Any] | None = None,
) -> dict[str, Any]:
    """Runs one literature watch sweep: query Discover (+ optional seed citations), deduplicate, optionally auto-import."""
    def _log(msg: str) -> None:
        if emit:
            emit(msg)

    _log(f"Running watcher '{watcher.name}' for query: {watcher.query}")
    found = await discover_literature_compact(
        repo,
        llm_router,
        query=watcher.query,
        mode="keyword",
        sort="recent",
        limit=10,
        project_id=watcher.project_id,
    )
    candidates: list[dict[str, Any]] = list(found.get("candidates") or [])

    if watcher.seed_paper_id:
        seed = repo.get_paper(watcher.seed_paper_id)
        ref = (seed.doi or seed.arxiv_id) if seed else ""
        if ref:
            _log(f"Checking new citations for seed '{seed.title[:50]}'")
            try:
                graph = await snowball_literature_compact(
                    repo, paper_ref=ref, relation="citations", limit=10, project_id=watcher.project_id
                )
                seen = {c.get("identifier") or c.get("title") for c in candidates}
                for item in graph.get("candidates") or []:
                    key = item.get("identifier") or item.get("title")
                    if key and key not in seen:
                        candidates.append(item)
                        seen.add(key)
            except Exception as exc:
                _log(f"Citation check skipped: {exc}")

    new_candidates = [c for c in candidates if not c.get("in_library")]
    imported_ids: list[str] = []
    if watcher.auto_import:
        for cand in new_candidates[:5]:
            ident = cand.get("identifier") or cand.get("doi") or cand.get("arxiv_id")
            if not ident or not cand.get("open_access"):
                continue
            _log(f"Auto-importing OA paper: {cand.get('title', ident)[:70]}")
            try:
                res = await import_paper_smart(
                    repo, rag, project_id=watcher.project_id, identifier=str(ident)
                )
                pid = (res.get("paper") or {}).get("id")
                if pid:
                    imported_ids.append(pid)
            except Exception as exc:
                _log(f"Skipped auto-import for {ident}: {exc}")

    summary = {
        "watcher_id": watcher.id,
        "watcher_name": watcher.name,
        "query": watcher.query,
        "total_candidates": len(candidates),
        "new_count": len(new_candidates),
        "new_candidates": new_candidates[:10],
        "imported_paper_ids": imported_ids,
    }
    repo.update_watcher(watcher.id, last_result=summary, mark_run=True)
    return summary


async def watcher_scheduler_loop(db: Database, run_engine: Any, poll_seconds: int = 900) -> None:
    """Periodic background scheduler checking due literature watchers (disabled in pytest)."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    while True:
        await asyncio.sleep(poll_seconds)
        try:
            repo = Repository(db)
            for watcher in repo.list_due_watchers():
                run_engine.start_run(
                    AgentRunCreate(
                        kind="watcher_sweep",
                        goal=f"Scheduled watcher: {watcher.name}",
                        project_id=watcher.project_id,
                        actor_name="folia-scheduler",
                        params={"watcher_id": watcher.id},
                    )
                )
        except Exception:
            logger.exception("Watcher scheduler sweep failed")
