from __future__ import annotations

import asyncio
import json
import logging
import os
import sys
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
    require_scope,
    resolve_principal_from_headers,
    scope_for_request,
    use_principal,
)
from backend.agent.routes import agent_router
from backend.agent.runs import get_run_engine
from backend.agent.watchers import watcher_scheduler_loop
from backend.api.routes import router
from backend.config import settings
from backend.db.database import get_db
from backend.db.repositories import Repository
from backend.mcp.local_access import ensure_local_access, write_tool_cache
from backend.mcp.server import build_mcp_server, describe_server
from backend.rag.indexer import worker as index_worker
from backend.research.alerts import alert_loop
from backend.research.routes import research_router

logger = logging.getLogger(__name__)

ALLOWED_ORIGINS = [
    "http://localhost:1420",
    "http://127.0.0.1:1420",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://tauri.localhost",
    "https://tauri.localhost",
    "tauri://localhost",
]


def _hostname(value: str) -> str:
    """Host part of a ``Host`` header or of an origin's authority."""
    host = value.strip().lower()
    if host.startswith("["):
        return host[1:].split("]", 1)[0]
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


class _LocalOnlyASGI:
    """Answers only to this computer.

    A web page can point its own domain at 127.0.0.1 and then read a local server as if it were its
    own (DNS rebinding). Its requests still carry the page's domain in ``Host``, so they stop here.
    """

    def __init__(self, app: Any) -> None:
        self.app = app
        self.hosts = {"127.0.0.1", "localhost", "::1"} | {
            h.strip().lower() for h in settings.allowed_hosts.split(",") if h.strip()
        }
        if os.environ.get("PYTEST_CURRENT_TEST") or "pytest" in sys.modules:
            self.hosts.add("testserver")

    def _origin_ok(self, origin: str, path: str) -> bool:
        if not origin or origin in ALLOWED_ORIGINS:
            return True
        scheme, _, authority = origin.partition("://")
        if scheme not in ("http", "https") or _hostname(authority) not in self.hosts:
            return False
        # Local web tools may use the agent endpoints, which ask for a token. The app's own API does
        # not, so there only the app's origins and the server itself are welcome.
        return not path.startswith("/api") or authority == f"{settings.host}:{settings.port}"

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.lower(): v.decode("latin1") for k, v in scope.get("headers") or []}
        origin = headers.get(b"origin", "").rstrip("/").lower()
        if _hostname(headers.get(b"host", "")) in self.hosts and self._origin_ok(
            origin, scope.get("path", "")
        ):
            await self.app(scope, receive, send)
            return
        err = AgentActionError(
            "NOT_LOCAL",
            "Folia only answers to programs on this computer.",
            f"Use http://127.0.0.1:{settings.port}.",
            http_status=403,
        )
        await JSONResponse(status_code=403, content=err.to_envelope())(scope, receive, send)


class _McpAuthASGI:
    """Checks the token on `/mcp` and runs the request with that agent's permissions."""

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
        require_tok = bool(sec.get("require_token_for_mcp", True))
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
        ],
    )
    mcp_http_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        transport_security=transport_sec,
        json_response=True,
        # Every call stands on its own: it uses the permissions of its own token, and agents keep
        # working after Folia restarts.
        stateless_http=True,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        settings.ensure_dirs()
        db = get_db()
        repo = Repository(db)
        repo.recover_interrupted_runs()
        try:
            ensure_local_access(repo)
            write_tool_cache(repo, await describe_server(mcp_server))
        except OSError:
            logger.exception("Could not write the files that local agents use to connect")
        background: list[asyncio.Task[None]] = []
        if not os.environ.get("PYTEST_CURRENT_TEST"):
            background = [
                asyncio.create_task(watcher_scheduler_loop(db, get_run_engine(db))),
                asyncio.create_task(index_worker.run(db)),
                asyncio.create_task(alert_loop(db)),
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
                "Ask the user to do it in Folia: this belongs to the person, not to agents.",
                http_status=403,
            )
            return JSONResponse(status_code=403, content=err.to_envelope())

        with use_principal(principal):
            if scope := scope_for_request(request.method, path):
                try:
                    require_scope(scope)
                except AgentActionError as exc:
                    return JSONResponse(status_code=exc.http_status, content=exc.to_envelope())
            return await call_next(request)

    app.include_router(router)
    app.include_router(agent_router)
    app.include_router(a2a_router)
    app.include_router(research_router)
    # Mount Streamable HTTP MCP last so FastAPI routes take precedence with zero 307 redirects.
    app.mount("/", _McpAuthASGI(mcp_http_app))
    app.add_middleware(_LocalOnlyASGI)  # last added, first to see a request
    return app


app = create_app()


def run() -> None:
    uvicorn.run("backend.main:app", host=settings.host, port=settings.port, reload=False)


if __name__ == "__main__":
    run()
