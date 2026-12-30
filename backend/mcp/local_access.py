"""The credentials that let programs on this computer reach a running Folia.

``bridge.json`` sits in the data folder. The ``folia-mcp`` bridge reads the address and the token
from it, so nobody has to copy a token into an agent's configuration.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

from backend import __version__
from backend.agent.auth import LOCAL_TOKEN_NAME, generate_token, hash_token
from backend.config import settings
from backend.db.repositories import Repository

BRIDGE_FILE = "bridge.json"
CACHE_FILE = "mcp-cache.json"


def bridge_path(repo: Repository) -> Path:
    return repo.db.db_path.parent / BRIDGE_FILE


def app_executable() -> str:
    """The Folia window's program, or "" when running from source."""
    if explicit := os.environ.get("FOLIA_APP_EXE"):
        return explicit
    if not getattr(sys, "frozen", False):
        return ""
    folder = Path(sys.executable).resolve().parent
    names = ("folia.exe", "Folia.exe") if sys.platform == "win32" else ("folia", "Folia")
    return next((str(folder / n) for n in names if (folder / n).is_file()), "")


def _read(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_private(path: Path, data: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def ensure_local_access(repo: Repository) -> str:
    """Creates or reuses the token for programs on this computer and refreshes ``bridge.json``."""
    path = bridge_path(repo)
    token = str(_read(path).get("token") or "")
    known = repo.find_agent_token_by_hash(hash_token(token)) if token else None
    if known is None or known.name != LOCAL_TOKEN_NAME:
        repo.revoke_agent_tokens_named(LOCAL_TOKEN_NAME)
        token, prefix, digest = generate_token()
        repo.create_agent_token(
            name=LOCAL_TOKEN_NAME,
            token_prefix=prefix,
            token_hash=digest,
            scopes=["read", "discover", "write"],
            daily_budget_usd=0.0,
        )
    _write_private(
        path,
        {
            "url": f"http://127.0.0.1:{settings.port}/mcp",
            "token": token,
            "app": app_executable(),
            "version": __version__,
        },
    )
    return token


def write_tool_cache(repo: Repository, lists: dict[str, Any]) -> None:
    """What the bridge answers while Folia is closed, so agents still see the tools."""
    path = repo.db.db_path.parent / CACHE_FILE
    path.write_text(json.dumps(lists, ensure_ascii=False), encoding="utf-8")
