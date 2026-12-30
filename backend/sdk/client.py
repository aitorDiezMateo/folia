from __future__ import annotations

import time
from pathlib import Path
from typing import Any

import httpx

from backend.agent.auth import ALL_LOCAL_SCOPES, AgentPrincipal, make_agent_router, use_principal
from backend.agent.service import (
    discover_literature_compact,
    export_bibtex_bundle,
    get_paper_outline,
    import_paper_smart,
    read_paper_section,
    search_library_grounded,
    snowball_literature_compact,
)
from backend.config import settings
from backend.db.database import Database
from backend.db.repositories import Repository
from backend.rag.engine import HybridRAGEngine
from backend.research.evidence import find_evidence


class FoliaClient:
    """Synchronous HTTP client for Folia's REST, Agent Run, Watcher, and A2A endpoints."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8765",
        *,
        token: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = httpx.Client(base_url=self.base_url, headers=headers, timeout=timeout)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> FoliaClient:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def _req(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = self._client.request(method, path, **kwargs)
        resp.raise_for_status()
        return resp.json() if "application/json" in resp.headers.get("content-type", "") else resp.text

    def health(self) -> dict[str, Any]:
        return self._req("GET", "/api/health")

    def list_projects(self) -> list[dict[str, Any]]:
        return self._req("GET", "/api/projects")

    def list_papers(self, project_id: str | None = None, status: str | None = None) -> list[dict[str, Any]]:
        params = {k: v for k, v in (("project_id", project_id), ("status", status)) if v}
        return self._req("GET", "/api/papers", params=params)

    def get_paper_outline(self, paper_id: str) -> list[dict[str, Any]]:
        return self._req("GET", f"/api/papers/{paper_id}/sections")

    def search(
        self,
        query: str,
        *,
        project_id: str | None = None,
        paper_id: str | None = None,
        top_k: int = 6,
    ) -> list[dict[str, Any]]:
        return self._req(
            "POST",
            "/api/search",
            json={"query": query, "project_id": project_id, "paper_id": paper_id, "top_k": top_k},
        )

    def discover(
        self,
        query: str,
        *,
        mode: str = "keyword",
        limit: int = 10,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        return self._req(
            "POST",
            "/api/discover/search",
            json={"query": query, "mode": mode, "limit": limit, "project_id": project_id},
        )

    def snowball(
        self,
        paper_ref: str,
        *,
        relation: str = "citations",
        limit: int = 10,
        project_id: str | None = None,
    ) -> dict[str, Any]:
        return self._req(
            "POST",
            "/api/discover/graph",
            json={"paper_ref": paper_ref, "relation": relation, "limit": limit, "project_id": project_id},
        )

    def import_paper(self, project_id: str, identifier: str) -> dict[str, Any]:
        return self._req(
            "POST",
            f"/api/projects/{project_id}/papers/import-identifier",
            json={"identifier": identifier},
        )

    def export_bibtex(self, project_id: str) -> str:
        return self._req("GET", f"/api/projects/{project_id}/bib")

    def extract_algorithm_spec(self, paper_id: str, *, focus: str = "", save_artifact: bool = True) -> dict[str, Any]:
        return self._req(
            "POST",
            f"/api/papers/{paper_id}/algorithm-spec",
            json={"focus": focus, "save_artifact": save_artifact},
        )

    def create_run(
        self,
        *,
        kind: str,
        goal: str,
        project_id: str = "",
        paper_id: str = "",
        requires_approval: bool = False,
        budget_usd_limit: float = 1.0,
        params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self._req(
            "POST",
            "/api/agent/runs",
            json={
                "kind": kind,
                "goal": goal,
                "project_id": project_id,
                "paper_id": paper_id,
                "requires_approval": requires_approval,
                "budget_usd_limit": budget_usd_limit,
                "params": params or {},
            },
        )

    def get_run(self, run_id: str) -> dict[str, Any]:
        return self._req("GET", f"/api/agent/runs/{run_id}")

    def approve_run(self, run_id: str) -> dict[str, Any]:
        return self._req("POST", f"/api/agent/runs/{run_id}/approve")

    def cancel_run(self, run_id: str) -> dict[str, Any]:
        return self._req("POST", f"/api/agent/runs/{run_id}/cancel")

    def wait_for_run(self, run_id: str, *, timeout: float = 60.0, poll_interval: float = 0.5) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            run = self.get_run(run_id)
            if run.get("status") in ("completed", "failed", "cancelled", "paused_for_approval"):
                return run
            time.sleep(poll_interval)
        return self.get_run(run_id)

    def list_watchers(self, project_id: str | None = None) -> list[dict[str, Any]]:
        params = {"project_id": project_id} if project_id else None
        return self._req("GET", "/api/agent/watchers", params=params)

    def create_watcher(self, **body: Any) -> dict[str, Any]:
        return self._req("POST", "/api/agent/watchers", json=body)

    def trigger_watcher(self, watcher_id: str) -> dict[str, Any]:
        return self._req("POST", f"/api/agent/watchers/{watcher_id}/run")


class AsyncFoliaClient:
    """Async HTTP client for Folia sidecar automation."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8765",
        *,
        token: str | None = None,
        timeout: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._client = httpx.AsyncClient(base_url=self.base_url, headers=headers, timeout=timeout)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> AsyncFoliaClient:
        return self

    async def __aexit__(self, *_exc: object) -> None:
        await self.aclose()

    async def _req(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = await self._client.request(method, path, **kwargs)
        resp.raise_for_status()
        return resp.json() if "application/json" in resp.headers.get("content-type", "") else resp.text

    async def health(self) -> dict[str, Any]:
        return await self._req("GET", "/api/health")

    async def list_projects(self) -> list[dict[str, Any]]:
        return await self._req("GET", "/api/projects")

    async def list_papers(self, project_id: str | None = None) -> list[dict[str, Any]]:
        return await self._req("GET", "/api/papers", params={"project_id": project_id} if project_id else None)

    async def search(self, query: str, *, project_id: str | None = None, top_k: int = 6) -> list[dict[str, Any]]:
        return await self._req("POST", "/api/search", json={"query": query, "project_id": project_id, "top_k": top_k})

    async def create_run(self, **body: Any) -> dict[str, Any]:
        return await self._req("POST", "/api/agent/runs", json=body)

    async def get_run(self, run_id: str) -> dict[str, Any]:
        return await self._req("GET", f"/api/agent/runs/{run_id}")


class LocalFoliaClient:
    """Zero-HTTP embedded SDK running directly against Folia's local SQLite workspace."""

    def __init__(self, db_path: Path | str | None = None, *, actor_name: str = "python-sdk") -> None:
        path = Path(db_path) if db_path else settings.db_path
        self.db = Database(path)
        self.repo = Repository(self.db)
        self.rag = HybridRAGEngine(self.db, self.repo)
        self.principal = AgentPrincipal(actor_type="agent", name=actor_name, scopes=ALL_LOCAL_SCOPES)

    def list_projects(self) -> list[dict[str, Any]]:
        return [p.model_dump() for p in self.repo.list_projects()]

    def list_papers(self, project_id: str | None = None) -> list[dict[str, Any]]:
        return [p.model_dump() for p in self.repo.list_papers(project_id=project_id)]

    def get_paper_outline(self, paper_id: str) -> dict[str, Any]:
        return get_paper_outline(self.repo, paper_id)

    def read_section(self, paper_id: str, section_key: str, *, max_chars: int = 8000, offset: int = 0) -> dict[str, Any]:
        return read_paper_section(self.repo, paper_id, section_key, max_chars=max_chars, offset=offset)

    def export_bibtex(self, project_id: str | None = None, paper_id: str | None = None) -> dict[str, Any]:
        return export_bibtex_bundle(self.repo, project_id=project_id, paper_id=paper_id)

    async def search(self, query: str, *, project_id: str | None = None, paper_id: str | None = None, top_k: int = 6) -> list[dict[str, Any]]:
        return await search_library_grounded(
            self.repo, self.rag, query=query, project_id=project_id, paper_id=paper_id, top_k=top_k
        )

    async def discover(self, query: str, *, mode: str = "keyword", limit: int = 10) -> dict[str, Any]:
        with use_principal(self.principal):
            return await discover_literature_compact(
                self.repo, make_agent_router(self.repo, operation="sdk_discover"), query=query, mode=mode, limit=limit
            )

    async def snowball(self, paper_ref: str, *, relation: str = "citations", limit: int = 10) -> dict[str, Any]:
        return await snowball_literature_compact(self.repo, paper_ref=paper_ref, relation=relation, limit=limit)

    async def import_paper(self, project_id: str, identifier: str) -> dict[str, Any]:
        with use_principal(self.principal):
            return await import_paper_smart(self.repo, self.rag, project_id=project_id, identifier=identifier)

    async def find_evidence(
        self,
        claim: str,
        *,
        counter_claim: str = "",
        project_id: str | None = None,
        paper_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Literal passages, with their page, that speak for or against a claim."""
        return await find_evidence(
            self.repo,
            self.rag,
            claim=claim,
            counter_claim=counter_claim,
            project_id=project_id,
            paper_ids=paper_ids,
        )
