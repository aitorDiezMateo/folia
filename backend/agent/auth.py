from __future__ import annotations

import hashlib
import re
import secrets
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from backend.db.repositories import Repository
from backend.llm.providers import BudgetExceededError, LLMRouter

VALID_SCOPES: frozenset[str] = frozenset({"read", "discover", "write", "spend_llm"})
ALL_LOCAL_SCOPES: frozenset[str] = VALID_SCOPES
TOKEN_PREFIX = "folia_tok_"

#: The token in ``bridge.json``. What it may do is a setting, because one token serves every
#: agent the user connects on this computer.
LOCAL_TOKEN_NAME = "folia-local-agents"
DEFAULT_LOCAL_SCOPES: tuple[str, ...] = ("read", "discover", "write")
CLIENT_HEADER = "x-folia-client"

# Only the person in front of the app may do these: grant access, approve an agent's work, spend
# settings, or connect other programs.
_HUMAN_ONLY = re.compile(r"^/api/(agent/tokens|agent/reviews|mcp/clients|mcp/bundle|search/model)(/|$)")
_HUMAN_ONLY_WRITES = re.compile(
    r"^/api/(settings|usage|reading-context|agent/runs/[^/]+/approve)(/|$)"
)
# POST endpoints that do not change the library.
_READ_POSTS = re.compile(r"^/api/(search|references/check|evidence|quotes/check)$")
_DISCOVER_POSTS = re.compile(
    r"^/api/(discover/|agent/runs$|projects/[^/]+/review/searches(/[^/]+/repeat)?$)"
)


class AgentActionError(Exception):
    """Structured error carrying an actionable fix so agents self-correct."""

    def __init__(
        self,
        code: str,
        message: str,
        suggested_fix: str,
        *,
        http_status: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.suggested_fix = suggested_fix
        self.http_status = http_status

    def to_envelope(self) -> dict[str, Any]:
        return {
            "ok": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "suggested_fix": self.suggested_fix,
            },
        }


@dataclass(frozen=True)
class AgentPrincipal:
    actor_type: str = "agent"  # "human" | "agent"
    name: str = "local-agent"
    scopes: frozenset[str] = field(default_factory=lambda: ALL_LOCAL_SCOPES)
    token_id: str = ""
    daily_budget_usd: float | None = None
    run_id: str = ""
    #: Connected through ``bridge.json``: the name is only what the program says it is.
    shared_token: bool = False

    @property
    def actor_tag(self) -> str:
        if self.actor_type == "human":
            return "human"
        clean = (self.name or "agent").strip().replace(":", "-")[:60]
        return f"agent:{clean}"

    def has_scope(self, scope: str) -> bool:
        return scope in self.scopes


_current_principal: ContextVar[AgentPrincipal | None] = ContextVar(
    "folia_current_principal", default=None
)


def current_principal() -> AgentPrincipal | None:
    return _current_principal.get()


@contextmanager
def use_principal(principal: AgentPrincipal | None) -> Iterator[None]:
    token = _current_principal.set(principal)
    try:
        yield
    finally:
        _current_principal.reset(token)


def generate_token() -> tuple[str, str, str]:
    """Returns ``(plaintext_token, display_prefix, sha256_hex)``."""
    raw = f"{TOKEN_PREFIX}{secrets.token_urlsafe(24)}"
    prefix = f"{raw[:16]}...{raw[-4:]}"
    return raw, prefix, hash_token(raw)


def hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def extract_raw_token(headers: Mapping[str, str]) -> str:
    """Pulls a Folia agent token from ``Authorization: Bearer ...`` or ``X-Folia-Token``."""
    lowered = {str(k).lower(): str(v) for k, v in headers.items()}
    explicit = lowered.get("x-folia-token", "").strip()
    if explicit:
        return explicit
    auth = lowered.get("authorization", "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return ""


def is_path_blocked_for_agent(method: str, path: str) -> bool:
    if _HUMAN_ONLY.match(path):
        return True
    return method.upper() not in ("GET", "HEAD", "OPTIONS") and bool(_HUMAN_ONLY_WRITES.match(path))


def scope_for_request(method: str, path: str) -> str:
    """The permission a token needs for a REST call; "" when the endpoint checks it itself."""
    if path.startswith("/api/a2a/") or path == "/api/health":
        return ""
    if method.upper() in ("GET", "HEAD", "OPTIONS") or _READ_POSTS.match(path):
        return "read"
    return "discover" if _DISCOVER_POSTS.match(path) else "write"


def local_scopes(repo: Repository) -> frozenset[str]:
    """What the user lets the agents on this computer do."""
    sec = repo.get_all_settings().get("agent_security") or {}
    allowed = sec.get("local_agent_scopes")
    chosen = allowed if isinstance(allowed, list) else DEFAULT_LOCAL_SCOPES
    return frozenset(s for s in chosen if s in VALID_SCOPES)


def _client_name(headers: Mapping[str, str]) -> str:
    raw = next((str(v) for k, v in headers.items() if str(k).lower() == CLIENT_HEADER), "")
    return re.sub(r"[^\w .()-]+", "", raw).strip()[:60]


def resolve_principal_from_headers(
    repo: Repository,
    headers: Mapping[str, str],
    *,
    default_local_name: str = "local-mcp",
    require_token: bool = False,
) -> AgentPrincipal:
    raw = extract_raw_token(headers)
    if not raw:
        if require_token:
            raise AgentActionError(
                "TOKEN_REQUIRED",
                "Authentication token is required for this endpoint.",
                "In Folia, open Settings -> MCP & Agents and connect this program, or create a token "
                "there and send it as 'Authorization: Bearer folia_tok_...'.",
                http_status=401,
            )
        sec = repo.get_all_settings().get("agent_security") or {}
        daily = float(sec.get("daily_agent_budget_usd") or 5.0)
        return AgentPrincipal(
            actor_type="agent",
            name=default_local_name,
            scopes=ALL_LOCAL_SCOPES,
            daily_budget_usd=daily,
        )

    tok = repo.find_agent_token_by_hash(hash_token(raw))
    if not tok:
        raise AgentActionError(
            "INVALID_TOKEN",
            "The provided agent token is invalid or has been revoked.",
            "Verify the token or issue a new one from Settings -> MCP & Agents (or `folia tokens create`).",
            http_status=401,
        )
    repo.touch_agent_token(tok.id)
    if tok.name == LOCAL_TOKEN_NAME:
        sec = repo.get_all_settings().get("agent_security") or {}
        return AgentPrincipal(
            actor_type="agent",
            name=_client_name(headers) or "local-agent",
            scopes=local_scopes(repo),
            token_id=tok.id,
            daily_budget_usd=float(sec.get("daily_agent_budget_usd") or 5.0),
            shared_token=True,
        )
    valid_scopes = frozenset(s for s in tok.scopes if s in VALID_SCOPES)
    return AgentPrincipal(
        actor_type="agent",
        name=tok.name,
        scopes=valid_scopes,
        token_id=tok.id,
        daily_budget_usd=tok.daily_budget_usd,
    )


def require_scope(scope: str) -> AgentPrincipal:
    """Checks the active principal's scope; local in-process calls without a principal get full access."""
    principal = current_principal()
    if principal is None:
        return AgentPrincipal(actor_type="agent", name="local-agent", scopes=ALL_LOCAL_SCOPES)
    if not principal.has_scope(scope):
        raise AgentActionError(
            "INSUFFICIENT_SCOPE",
            f"Agent '{principal.name}' lacks required scope '{scope}'.",
            f"Tell the user: this needs the '{scope}' permission, which they can grant in Folia, "
            "Settings -> MCP & Agents. Do not try to work around it.",
            http_status=403,
        )
    return principal


def require_human(action: str) -> None:
    """Refuses an agent, whatever its scopes."""
    principal = current_principal()
    if principal is not None and principal.actor_type == "agent":
        raise AgentActionError(
            "HUMAN_ONLY",
            f"Only the user can {action}.",
            "Ask the user to do it in Folia, in the Agents view.",
            http_status=403,
        )


def make_agent_router(
    repo: Repository,
    paper_id: str = "",
    operation: str = "",
    *,
    run_id: str = "",
    budget_usd_limit: float | None = None,
) -> LLMRouter:
    """Creates an LLMRouter wired with agent attribution and hard USD/scope guards."""
    principal = current_principal() or AgentPrincipal(
        actor_type="agent",
        name="local-agent",
        scopes=ALL_LOCAL_SCOPES,
        run_id=run_id,
    )
    effective_run_id = run_id or principal.run_id
    sec = repo.get_all_settings().get("agent_security") or {}
    daily_cap = (
        principal.daily_budget_usd
        if principal.daily_budget_usd is not None
        else float(sec.get("daily_agent_budget_usd") or 5.0)
    )

    def _guard(provider: str) -> None:
        if not principal.has_scope("spend_llm"):
            raise BudgetExceededError(
                f"Agent '{principal.name}' does not have the 'spend_llm' scope required to call paid provider '{provider}'."
            )
        if budget_usd_limit is not None and budget_usd_limit >= 0 and effective_run_id:
            spent_run = repo.get_run_spend(effective_run_id)
            if spent_run >= budget_usd_limit:
                raise BudgetExceededError(
                    f"Run budget exceeded (${spent_run:.4f} >= ${budget_usd_limit:.4f})."
                )
        if daily_cap is not None and daily_cap > 0:
            spent_day = repo.get_agent_daily_spend(
                # A shared token's name is self-declared, so its budget is the total of all agents.
                principal.name if principal.token_id and not principal.shared_token else None
            )
            if spent_day >= daily_cap:
                raise BudgetExceededError(
                    f"Agent daily budget exceeded (${spent_day:.4f} >= ${daily_cap:.4f})."
                )

    return LLMRouter(
        repo.get_all_settings(),
        usage_recorder=repo.record_llm_usage,
        rate_limit_recorder=repo.upsert_provider_rate_limits,
        default_paper_id=paper_id,
        default_operation=operation,
        actor_type="agent",
        actor_name=principal.name,
        run_id=effective_run_id,
        budget_guard=_guard,
    )
