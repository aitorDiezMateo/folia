"""Connecting agent apps: their configuration files, and the bridge that they start."""

from __future__ import annotations

import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
import tomllib
import zipfile
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
import uvicorn
from fastapi.testclient import TestClient

from backend.agent.auth import generate_token
from backend.config import settings
from backend.db.database import Database, set_db
from backend.db.repositories import Repository
from backend.main import create_app
from backend.mcp import clients


@pytest.fixture()
def home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A computer with every app installed and nothing connected."""
    folder = tmp_path / "home"
    appdata = folder / "AppData" / "Roaming"
    monkeypatch.setattr(clients, "_home", lambda: folder)
    monkeypatch.setattr(clients, "_appdata", lambda: appdata)
    monkeypatch.setattr(clients, "_claude_program", lambda: None)
    monkeypatch.setenv("LOCALAPPDATA", str(folder / "AppData" / "Local"))
    monkeypatch.setattr(settings, "data_dir", tmp_path / "library")
    monkeypatch.setenv("FOLIA_BRIDGE_EXE", str(folder / "Program ñ" / "folia-mcp.exe"))
    for part in (appdata / "Claude", appdata / "Code" / "User", folder / ".cursor", folder / ".codex"):
        part.mkdir(parents=True)
    (folder / ".gemini" / "antigravity").mkdir(parents=True)
    return folder


@pytest.fixture()
def api(tmp_path: Path, home: Path) -> Iterator[TestClient]:
    set_db(Database(tmp_path / "folia.db"))
    with TestClient(create_app()) as c:
        yield c


def _status(api: TestClient) -> dict[str, str]:
    return {c["id"]: c["status"] for c in api.get("/api/mcp/clients").json()["clients"]}


FILE_APPS = ["claude-desktop", "antigravity", "cursor", "vscode", "codex"]


def test_connect_and_disconnect_every_app(api: TestClient) -> None:
    assert _status(api) == {**dict.fromkeys(FILE_APPS, "available"), "claude-code": "not_installed"}
    for app_id in FILE_APPS:
        done = api.put(f"/api/mcp/clients/{app_id}")
        assert done.status_code == 200, done.text
        assert done.json()["status"] == "connected"
        text = Path(done.json()["file"]).read_text(encoding="utf-8")
        assert "folia_tok" not in text  # configurations carry no secret
        assert api.delete(f"/api/mcp/clients/{app_id}").json()["status"] == "available"
    assert api.put("/api/mcp/clients/nope").status_code == 404


def test_everything_else_in_the_file_stays(api: TestClient, home: Path) -> None:
    cursor = home / ".cursor" / "mcp.json"
    before = {"mcpServers": {"other": {"command": "x", "env": {"K": "é"}}, "folia": {"url": "http://127.0.0.1:8765/mcp"}}, "z": 1}
    cursor.write_text(json.dumps(before, ensure_ascii=False, indent=4), encoding="utf-8")
    assert _status(api)["cursor"] == "outdated"  # the address without a token no longer works
    api.put("/api/mcp/clients/cursor")
    text = cursor.read_text(encoding="utf-8")
    after = json.loads(text)
    assert after["mcpServers"]["other"] == before["mcpServers"]["other"] and after["z"] == 1
    assert "url" not in after["mcpServers"]["folia"] and '\n    "mcpServers"' in text and "é" in text
    assert json.loads((home / ".cursor" / "mcp.json.before-folia").read_text(encoding="utf-8")) == before

    codex = home / ".codex" / "config.toml"
    original = '# mine\nmodel = "x"\n\n[mcp_servers.a]\ncommand = "a" # keep\n\n[mcp_servers.folia]\ncommand = "old"\nargs = [\n  "a",\n]\n\n[mcp_servers.folia.env]\nA = "1"\n\n[tools]\nweb = true\n'
    codex.write_text(original, encoding="utf-8")
    assert api.put("/api/mcp/clients/codex").json()["status"] == "connected"
    text = codex.read_text(encoding="utf-8")
    parsed = tomllib.loads(text)
    assert "# mine" in text and "# keep" in text and parsed["tools"] == {"web": True}
    assert parsed["mcp_servers"]["folia"] == clients.server_entry()
    api.delete("/api/mcp/clients/codex")
    assert tomllib.loads(codex.read_text(encoding="utf-8"))["mcp_servers"] == {"a": {"command": "a"}}


@pytest.mark.parametrize(
    ("app_id", "file", "text"),
    [
        ("cursor", ".cursor/mcp.json", '{\n  // mine\n  "mcpServers": {}\n}'),
        ("cursor", ".cursor/mcp.json", '{"mcpServers": []}'),
        ("codex", ".codex/config.toml", "broken = "),
        ("codex", ".codex/config.toml", 'mcp_servers = { folia = { command = "x" } }\n'),
    ],
)
def test_a_file_it_cannot_understand_is_left_alone(api: TestClient, home: Path, app_id: str, file: str, text: str) -> None:
    path = home / file
    path.write_text(text, encoding="utf-8")
    refused = api.put(f"/api/mcp/clients/{app_id}")
    assert refused.status_code == 409 and "by hand" in refused.json()["detail"]
    assert path.read_text(encoding="utf-8") == text


def test_only_the_user_connects_apps(api: TestClient) -> None:
    raw, prefix, digest = generate_token()
    Repository(clients_db()).create_agent_token(
        name="bot", token_prefix=prefix, token_hash=digest, scopes=["read", "write"], daily_budget_usd=0.0
    )
    headers = {"Authorization": f"Bearer {raw}"}
    assert api.put("/api/mcp/clients/cursor", headers=headers).status_code == 403
    assert api.get("/api/mcp/bundle", headers=headers).status_code == 403


def clients_db() -> Database:
    from backend.db.database import get_db

    return get_db()


def test_desktop_extension(api: TestClient, home: Path) -> None:
    assert api.get("/api/mcp/info").json()["config_snippet"]["mcpServers"]["folia"]["command"].endswith("folia-mcp.exe")
    exe = Path(os.environ["FOLIA_BRIDGE_EXE"])
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"program")
    with zipfile.ZipFile(io.BytesIO(api.get("/api/mcp/bundle").content)) as z:
        manifest = json.loads(z.read("manifest.json"))
        assert z.read(manifest["server"]["entry_point"]) == b"program"
        assert z.read("icon.png")[:4] == b"\x89PNG"
        assert len(manifest["tools"]) == 20


# --- the bridge -------------------------------------------------------------------------------

BRIDGE = Path(__file__).resolve().parents[2] / "src-tauri" / "target" / "release" / clients._BRIDGE_NAME
needs_bridge = pytest.mark.skipif(not BRIDGE.is_file(), reason="folia-mcp is not built")


class _Bridge:
    def __init__(self, data_dir: Path) -> None:
        self.p = subprocess.Popen(
            [str(BRIDGE), "--data-dir", str(data_dir)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8"
        )
        self.n = 0

    def send(self, method: str, params: dict[str, Any] | None = None, *, notify: bool = False) -> int:
        self.n += 1
        message: dict[str, Any] = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notify:
            message["id"] = self.n
        assert self.p.stdin
        self.p.stdin.write(json.dumps(message, ensure_ascii=False) + "\n")
        self.p.stdin.flush()
        return self.n

    def read(self) -> dict[str, Any]:
        assert self.p.stdout
        return json.loads(self.p.stdout.readline())

    def ask(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        n = self.send(method, params)
        reply = self.read()
        assert reply["id"] == n
        return reply

    def greet(self, version: str = "2025-06-18") -> dict[str, Any]:
        hello = self.ask(
            "initialize",
            {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "Tëst App", "version": "1"}},
        )["result"]
        self.send("notifications/initialized", notify=True)
        return hello

    def close(self) -> int:
        assert self.p.stdin
        self.p.stdin.close()
        return self.p.wait(timeout=10)


@pytest.fixture()
def running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[tuple[Path, uvicorn.Server]]:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    monkeypatch.setattr(settings, "port", port)
    set_db(Database(tmp_path / "folia.db"))
    server = uvicorn.Server(uvicorn.Config(create_app(), host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run)
    thread.start()
    while not server.started:
        time.sleep(0.02)
    yield tmp_path, server
    server.should_exit = True
    thread.join()


@needs_bridge
def test_bridge_speaks_for_a_running_folia(running: tuple[Path, uvicorn.Server]) -> None:
    folder, server = running
    bridge = _Bridge(folder)
    try:
        assert bridge.greet()["protocolVersion"] == "2025-06-18"
        live = bridge.ask("tools/list")["result"]["tools"]
        assert len(live) == 20
        out = bridge.ask("tools/call", {"name": "list_projects", "arguments": {}})["result"]
        assert not out.get("isError") and "projects" in out["content"][0]["text"]
        failed = bridge.ask("tools/call", {"name": "get_paper_section", "arguments": {"paper_id": "ñ"}})["result"]
        assert failed["isError"]
        # Several calls at once: every one gets its own answer.
        sent = {bridge.send("tools/call", {"name": "list_projects", "arguments": {}}) for _ in range(8)}
        assert {bridge.read()["id"] for _ in sent} == sent

        # Folia closes: the tools are still listed, and a call says what to do.
        server.should_exit = True
        while server.started and _open(settings.port):
            time.sleep(0.05)
        assert bridge.ask("tools/list")["result"]["tools"] == live
        assert bridge.ask("ping")["result"] == {}
        closed = bridge.ask("tools/call", {"name": "list_projects", "arguments": {}})["result"]
        assert closed["isError"] and "open it" in closed["content"][0]["text"]
    finally:
        assert bridge.close() == 0


def _open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


@needs_bridge
def test_bridge_before_folia_was_ever_opened(tmp_path: Path) -> None:
    bridge = _Bridge(tmp_path / "nothing")
    reply = bridge.ask("tools/list")
    assert "open it once" in reply["error"]["message"]
    assert bridge.close() == 0


@needs_bridge
@pytest.mark.skipif(sys.platform == "win32", reason="on Windows the app opens through Explorer")
def test_bridge_opens_folia(tmp_path: Path) -> None:
    app = tmp_path / "folia"
    app.write_text(f"#!/bin/sh\ntouch {tmp_path / 'opened'}\n")
    app.chmod(0o755)
    (tmp_path / "bridge.json").write_text(json.dumps({"url": "http://127.0.0.1:1/mcp", "token": "t", "app": str(app)}))
    bridge = _Bridge(tmp_path)
    bridge.send("tools/call", {"name": "list_projects", "arguments": {}})
    for _ in range(100):
        if (tmp_path / "opened").exists():
            break
        time.sleep(0.05)
    bridge.p.kill()
    assert (tmp_path / "opened").exists()
