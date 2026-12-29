from __future__ import annotations

import hashlib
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

# Paths blocked whenever a request authenticates with an agent token.
_AGENT_BLOCKED_PREFIXES = ("/api/agent/tokens",)
_AGENT_BLOCKED_WRITE_PREFIXES = ("/api/settings",)
_AGENT_BLOCKED_DELETE_PREFIXES = ("/api/usage",)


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
    upper = method.upper()
    if any(path.startswith(p) for p in _AGENT_BLOCKED_PREFIXES):
        return True
    if upper not in ("GET", "HEAD", "OPTIONS"):
        if any(path.startswith(p) for p in _AGENT_BLOCKED_WRITE_PREFIXES):
            return True
    if upper == "DELETE" and any(path.startswith(p) for p in _AGENT_BLOCKED_DELETE_PREFIXES):
        return True
    return False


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
                "Create a scoped token in Settings -> MCP & Agents and pass 'Authorization: Bearer folia_tok_...'.",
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
            f"Issue a token containing '{scope}' in Settings -> MCP & Agents.",
            http_status=403,
        )
    return principal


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
                principal.name if principal.token_id else None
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
