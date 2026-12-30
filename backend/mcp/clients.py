"""Connects Folia to the agent apps installed on this computer.

Each app keeps its list of MCP servers in a file of its own. Folia adds, updates or removes only its
own entry there, keeps a copy of the file as it was, and gives up if it cannot understand the file.
The entry starts the ``folia-mcp`` bridge, so it contains no token.
"""

from __future__ import annotations

import io
import json
import os
import re
import shutil
import subprocess
import sys
import tomllib
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from backend import __version__
from backend.agent.auth import AgentActionError
from backend.config import settings

ENTRY = "folia"
BACKUP_SUFFIX = ".before-folia"
_REPO_ROOT = Path(__file__).resolve().parents[2]
_BRIDGE_NAME = "folia-mcp.exe" if sys.platform == "win32" else "folia-mcp"

Status = Literal["connected", "outdated", "available", "not_installed"]


def bridge_executable() -> Path | None:
    """The bridge program: next to the packaged app, or where cargo leaves it in a source checkout."""
    if explicit := os.environ.get("FOLIA_BRIDGE_EXE"):
        return Path(explicit)
    if getattr(sys, "frozen", False):
        found = Path(sys.executable).resolve().parent / _BRIDGE_NAME
        return found if found.is_file() else None
    built = _REPO_ROOT / "src-tauri" / "target" / "release" / _BRIDGE_NAME
    return built if built.is_file() else None


def server_entry() -> dict[str, Any]:
    """How an agent app starts Folia's server."""
    data_dir = str(settings.data_dir.resolve())
    if bridge := bridge_executable():
        return {"command": str(bridge), "args": ["--data-dir", data_dir]}
    if getattr(sys, "frozen", False):
        raise AgentActionError(
            "BRIDGE_MISSING",
            f"{_BRIDGE_NAME} is missing from the Folia folder.",
            "Install Folia again.",
            http_status=500,
        )
    return {
        "command": sys.executable,
        # -P: a folder called "mcp" in the agent's working folder must not hide the MCP library.
        "args": ["-P", "-m", "backend.mcp.server"],
        "env": {"PYTHONPATH": str(_REPO_ROOT), "FOLIA_DATA_DIR": data_dir},
    }


def _home() -> Path:
    return Path.home()


def _appdata() -> Path:
    if sys.platform == "win32":
        return Path(os.environ.get("APPDATA") or _home() / "AppData" / "Roaming")
    if sys.platform == "darwin":
        return _home() / "Library" / "Application Support"
    return Path(os.environ.get("XDG_CONFIG_HOME") or _home() / ".config")


def _claude_desktop_file() -> Path:
    # The Microsoft Store edition reads a private copy of AppData.
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA") or _home() / "AppData" / "Local")
        for folder in sorted(local.glob("Packages/Claude_*/LocalCache/Roaming/Claude")):
            return folder / "claude_desktop_config.json"
    return _appdata() / "Claude" / "claude_desktop_config.json"


def _antigravity_folder() -> Path:
    gemini = _home() / ".gemini"  # Gemini CLI uses this folder too, so look one level down
    return next((p for p in gemini.glob("antigravity*") if p.is_dir()), gemini / "antigravity")


@dataclass(frozen=True)
class _App:
    id: str
    name: str
    file: Callable[[], Path]
    #: Name of the server list inside the file.
    key: str = "mcpServers"
    format: Literal["json", "toml", "claude-code"] = "json"
    #: Folder whose presence means that the app is installed; the file's own by default.
    folder: Callable[[], Path] | None = None

    def installed(self) -> bool:
        if self.format == "claude-code":
            return _claude_program() is not None
        return (self.folder() if self.folder else self.file().parent).is_dir()


APPS: tuple[_App, ...] = (
    _App("claude-desktop", "Claude Desktop", _claude_desktop_file),
    _App("claude-code", "Claude Code", lambda: _home() / ".claude.json", format="claude-code"),
    _App(
        "antigravity",
        "Antigravity",
        lambda: _home() / ".gemini" / "config" / "mcp_config.json",
        folder=_antigravity_folder,
    ),
    _App("cursor", "Cursor", lambda: _home() / ".cursor" / "mcp.json"),
    _App("vscode", "VS Code", lambda: _appdata() / "Code" / "User" / "mcp.json", key="servers"),
    _App("codex", "Codex", lambda: _home() / ".codex" / "config.toml", key="mcp_servers", format="toml"),
)


def _claude_program() -> str | None:
    if found := shutil.which("claude"):
        return found
    local = _home() / ".local" / "bin" / ("claude.exe" if sys.platform == "win32" else "claude")
    return str(local) if local.is_file() else None


def _app(app_id: str) -> _App:
    for app in APPS:
        if app.id == app_id:
            return app
    raise AgentActionError(
        "UNKNOWN_APP", f"Folia does not know the app '{app_id}'.", "Copy the configuration by hand.", http_status=404
    )


def _unreadable(path: Path) -> AgentActionError:
    return AgentActionError(
        "CONFIG_UNREADABLE",
        f"Folia did not change {path} because it cannot read it safely.",
        "It may have comments or a typo. Copy the configuration from this screen and add it by hand.",
        http_status=409,
    )


def _load(app: _App) -> tuple[str, dict[str, Any]]:
    path = app.file()
    if not path.is_file():
        return "", {}
    try:
        text = path.read_text(encoding="utf-8-sig")
        if not text.strip():
            return "", {}
        data = tomllib.loads(text) if app.format == "toml" else json.loads(text)
    except (OSError, ValueError) as exc:
        raise _unreadable(path) from exc
    if not isinstance(data, dict) or not isinstance(data.get(app.key, {}), dict):
        raise _unreadable(path)
    return text, data


def _as_written(app: _App, entry: dict[str, Any]) -> dict[str, Any]:
    return {"type": "stdio", **entry} if app.id == "vscode" else entry


def _matches(found: Any, wanted: dict[str, Any]) -> bool:
    if not isinstance(found, dict):
        return False
    return all((found.get(k) or type(v)()) == v for k, v in wanted.items()) and "url" not in found


def status(app: _App) -> dict[str, Any]:
    out: dict[str, Any] = {"id": app.id, "name": app.name, "file": str(app.file()), "problem": ""}
    try:
        _, data = _load(app)
        found = data.get(app.key, {}).get(ENTRY)
        if found is not None:
            state: Status = "connected" if _matches(found, server_entry()) else "outdated"
        else:
            state = "available" if app.installed() else "not_installed"
    except AgentActionError as exc:
        state, out["problem"] = "available", f"{exc.message} {exc.suggested_fix}"
    return out | {"status": state}


def list_apps() -> list[dict[str, Any]]:
    return [status(app) for app in APPS]


def _save(path: Path, before: str, after: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if before:
        shutil.copy2(path, path.with_name(path.name + BACKUP_SUFFIX))
    tmp = path.with_name(path.name + ".folia-tmp")
    tmp.write_text(after, encoding="utf-8", newline="")
    os.replace(tmp, path)


def _edit_json(app: _App, entry: dict[str, Any] | None) -> None:
    before, data = _load(app)
    servers = dict(data.get(app.key, {}))
    if entry is None:
        servers.pop(ENTRY, None)
    else:
        servers[ENTRY] = entry
    indent = re.search(r'^([ \t]+)"', before, re.M)
    after = json.dumps({**data, app.key: servers}, ensure_ascii=False, indent=indent[1] if indent else 2) + "\n"
    _save(app.file(), before, after.replace("\n", "\r\n") if "\r\n" in before else after)


_TOML_ENTRY = re.compile(
    rf"^\[mcp_servers\.(?:{ENTRY}|\"{ENTRY}\")(?:\.[^\]\n]+)?\][^\n]*\n(?:(?!\[)[^\n]*(?:\n|\Z))*", re.M
)


def _edit_toml(app: _App, entry: dict[str, Any] | None) -> None:
    before, data = _load(app)
    newline = "\r\n" if "\r\n" in before else "\n"
    text = before.replace("\r\n", "\n")
    if text and not text.endswith("\n"):
        text += "\n"
    after = _TOML_ENTRY.sub("", text)
    if entry is not None:
        # A JSON string or list of strings is also valid TOML.
        lines = [f"[mcp_servers.{ENTRY}]"]
        lines += [f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in entry.items() if k != "env"]
        if env := entry.get("env"):
            lines += ["", f"[mcp_servers.{ENTRY}.env]"]
            lines += [f"{k} = {json.dumps(v, ensure_ascii=False)}" for k, v in env.items()]
        after = (after.rstrip("\n") + "\n\n" if after.strip() else "") + "\n".join(lines) + "\n"

    # The file was edited as text to keep its comments, so check that only Folia's entry changed.
    wanted = dict(data)
    servers = {k: v for k, v in data.get(app.key, {}).items() if k != ENTRY}
    if entry is not None:
        servers[ENTRY] = entry
    wanted.pop(app.key, None)
    if servers:
        wanted[app.key] = servers
    try:
        result = tomllib.loads(after)
    except tomllib.TOMLDecodeError as exc:
        raise _unreadable(app.file()) from exc
    if not result.get(app.key):
        result.pop(app.key, None)
    if result != wanted:
        raise _unreadable(app.file())
    _save(app.file(), before, after.replace("\n", newline))


def _edit_claude_code(entry: dict[str, Any] | None) -> None:
    """Claude Code rewrites its own file while it runs, so its command makes the change."""
    program = _claude_program()
    if program is None:
        raise AgentActionError(
            "APP_NOT_FOUND", "Claude Code is not installed on this computer.", "Install it and try again.", http_status=404
        )

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [program, "mcp", *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=60,
            cwd=_home(),
            stdin=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    try:
        run("remove", "--scope", "user", ENTRY)  # it fails when there is nothing to remove
        if entry is None:
            return
        env = [part for k, v in (entry.get("env") or {}).items() for part in ("--env", f"{k}={v}")]
        done = run("add", ENTRY, "--scope", "user", *env, "--", entry["command"], *entry["args"])
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AgentActionError(
            "APP_FAILED", f"Claude Code did not answer: {exc}", "Copy the command by hand.", http_status=502
        ) from exc
    if done.returncode:
        raise AgentActionError(
            "APP_FAILED",
            f"Claude Code refused the change: {(done.stderr or done.stdout).strip()[:300]}",
            "Copy the configuration from this screen and add it by hand.",
            http_status=502,
        )


def _edit(app: _App, entry: dict[str, Any] | None) -> dict[str, Any]:
    if app.format == "claude-code":
        _edit_claude_code(entry)
    elif app.format == "toml":
        _edit_toml(app, entry)
    else:
        _edit_json(app, None if entry is None else _as_written(app, entry))
    return status(app)


def connect(app_id: str) -> dict[str, Any]:
    return _edit(_app(app_id), server_entry())


def disconnect(app_id: str) -> dict[str, Any]:
    app = _app(app_id)
    return _edit(app, None) if status(app)["status"] in ("connected", "outdated") else status(app)


def desktop_extension(tools: list[dict[str, Any]]) -> bytes:
    """An ``.mcpb`` file: opened with Claude Desktop, it installs Folia's tools."""
    bridge = bridge_executable()
    if bridge is None:
        raise AgentActionError(
            "BRIDGE_MISSING",
            "The extension needs the folia-mcp program, which is not built.",
            "Run `cargo build --release --bin folia-mcp` in src-tauri.",
            http_status=409,
        )
    manifest = {
        "manifest_version": "0.3",
        "name": "folia",
        "display_name": "Folia",
        "version": __version__,
        "description": "Search, read and check the papers in your Folia library.",
        "author": {"name": "Folia Contributors"},
        "icon": "icon.png",
        "server": {
            "type": "binary",
            "entry_point": f"server/{_BRIDGE_NAME}",
            "mcp_config": {
                "command": f"${{__dirname}}/server/{_BRIDGE_NAME}",
                "args": ["--data-dir", str(settings.data_dir.resolve())],
                "env": {},
            },
        },
        "tools": tools,
        "compatibility": {"platforms": [sys.platform]},
        "license": "MIT",
    }
    icon = Path(__file__).with_name("icon.png")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        z.write(icon, "icon.png")
        program = zipfile.ZipInfo(f"server/{_BRIDGE_NAME}", (2026, 1, 1, 0, 0, 0))
        program.external_attr = 0o755 << 16
        program.compress_type = zipfile.ZIP_DEFLATED
        z.writestr(program, bridge.read_bytes())
    return out.getvalue()
