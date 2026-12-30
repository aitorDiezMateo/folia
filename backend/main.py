from __future__ import annotations

import asyncio
import json
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from mcp.server.transport_security import TransportSecuritySettings

from backend import __version__
from backend.agent.a2a import a2a_router
from backend.agent.auth import (
    ALL_LOCAL_SCOPES,
    AgentActionError,
    AgentPrincipal,
    extract_raw_token,
    is_path_blocked_for_agent,
    resolve_principal_from_headers,
    use_principal,
)
from backend.agent.routes import agent_router
from backend.agent.runs import get_run_engine
from backend.agent.watchers import watcher_scheduler_loop
from backend.api.routes import router
from backend.config import settings
from backend.db.database import get_db
from backend.db.repositories import Repository
from backend.mcp.server import build_mcp_server
from backend.rag.indexer import worker as index_worker

ALLOWED_ORIGINS = [
    "http://localhost:1420",
    "http://127.0.0.1:1420",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
]


class _McpAuthASGI:
    """ASGI wrapper validating optional bearer tokens and binding AgentPrincipal on `/mcp`."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") != "http" or not scope.get("path", "").startswith("/mcp"):
            await self.app(scope, receive, send)
            return

        headers = {
            k.decode("latin1").lower(): v.decode("latin1")
            for k, v in (scope.get("headers") or [])
        }
        repo = Repository(get_db())
        sec = repo.get_all_settings().get("agent_security") or {}
        require_tok = bool(sec.get("require_token_for_mcp", False))
        try:
            principal = resolve_principal_from_headers(
                repo, headers, default_local_name="local-mcp", require_token=require_tok
            )
        except AgentActionError as exc:
            body = json.dumps(exc.to_envelope()).encode("utf-8")
            await send(
                {
                    "type": "http.response.start",
                    "status": exc.http_status,
                    "headers": [(b"content-type", b"application/json")],
                }
            )
            await send({"type": "http.response.body", "body": body})
            return

        with use_principal(principal):
            await self.app(scope, receive, send)


def create_app() -> FastAPI:
    mcp_server = build_mcp_server()
    transport_sec = TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "testserver"],
        allowed_origins=[
            "http://127.0.0.1:*",
            "http://localhost:*",
            "http://tauri.localhost",
            "https://tauri.localhost",
            "tauri://localhost",
            "null",
        ],
    )
    mcp_http_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=transport_sec,
        json_response=True,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        settings.ensure_dirs()
        db = get_db()
        Repository(db).recover_interrupted_runs()
        background: list[asyncio.Task[None]] = []
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            background = [
                asyncio.create_task(watcher_scheduler_loop(db, get_run_engine(db))),
                asyncio.create_task(index_worker.run(db)),
            ]
        try:
            async with mcp_server.session_manager.run():
                yield
        finally:
            for task in background:
                task.cancel()
            await asyncio.gather(*background, return_exceptions=True)

    app = FastAPI(
        title="Folia Research IDE Sidecar",
        version=__version__,
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_ORIGINS,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def agent_auth_middleware(request: Request, call_next: Any) -> Any:
        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)

        raw_tok = extract_raw_token(request.headers)
        if not raw_tok:
            # Interactive local UI calls carry no agent token and run as human principal.
            human = AgentPrincipal(actor_type="human", name="local-ui", scopes=ALL_LOCAL_SCOPES)
            with use_principal(human):
                return await call_next(request)

        repo = Repository(get_db())
        try:
            principal = resolve_principal_from_headers(
                repo, request.headers, default_local_name="api-agent", require_token=True
            )
        except AgentActionError as exc:
            return JSONResponse(status_code=exc.http_status, content=exc.to_envelope())

        if is_path_blocked_for_agent(request.method, path):
            err = AgentActionError(
                "FORBIDDEN_FOR_AGENT",
                f"Agent tokens are not allowed to call {request.method} {path}.",
                "Manage settings, API keys, usage resets, and agent tokens from the human UI.",
                http_status=403,
            )
            return JSONResponse(status_code=403, content=err.to_envelope())

        with use_principal(principal):
            return await call_next(request)

    app.include_router(router)
    app.include_router(agent_router)
    app.include_router(a2a_router)
    # Mount Streamable HTTP MCP last so FastAPI routes take precedence with zero 307 redirects.
    app.mount("/", _McpAuthASGI(mcp_http_app))
    return app


app = create_app()


def run() -> None:
    uvicorn.run("backend.main:app", host=settings.host, port=settings.port, reload=False)


if __name__ == "__main__":
    run()
