"""Offline tests covering v1.0.0 release-readiness fixes (P0, P1, P2)."""

from __future__ import annotations

import asyncio
import json
import re
import socket
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from backend import __version__
from backend.config import _default_data_dir, install_dir
from backend.db.database import Database, set_db
from backend.db.models import ProjectCreate
from backend.db.repositories import Repository
from backend.ingestion import figures, metadata, parser
from backend.llm import providers
from backend.llm.providers import LLMRouter
from backend.main import create_app


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    instance = Database(tmp_path / "release_test.db")
    set_db(instance)
    return instance


@pytest.fixture()
def client(db: Database) -> TestClient:
    with TestClient(create_app()) as c:
        yield c


def test_version_sync_across_manifests() -> None:
    root = Path(__file__).resolve().parent.parent.parent
    pkg = json.loads((root / "package.json").read_text(encoding="utf-8"))
    tauri = json.loads((root / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8"))
    pyproject = (root / "backend" / "pyproject.toml").read_text(encoding="utf-8")
    cargo = (root / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")

    m_py = re.search(r'^version\s*=\s*"([^"]+)"', pyproject, re.M)
    m_cargo = re.search(r'^version\s*=\s*"([^"]+)"', cargo, re.M)
    assert m_py and m_cargo
    versions = {__version__, pkg["version"], tauri["version"], m_py.group(1), m_cargo.group(1)}
    assert versions == {"1.0.0"}, f"Mismatched versions: {versions}"


def test_default_data_dir_dev_vs_frozen(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(metadata, "re", re)  # no-op sanity
    monkeypatch.delenv("FOLIA_DATA_DIR", raising=False)

    monkeypatch.setattr("sys.frozen", False, raising=False)
    dev_dir = _default_data_dir()
    assert dev_dir.name == ".folia"

    monkeypatch.setattr("sys.frozen", True, raising=False)
    monkeypatch.setattr("sys.platform", "win32")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    assert _default_data_dir() == tmp_path / "local" / "Folia"

    monkeypatch.setattr("sys.platform", "darwin")
    assert _default_data_dir().parts[-2:] == ("Application Support", "Folia")

    monkeypatch.setattr("sys.platform", "linux")
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "xdg"))
    assert _default_data_dir() == tmp_path / "xdg" / "folia"


def test_packaged_service_finds_the_app_folder(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr("sys.executable", str(tmp_path / "Folia" / "sidecar" / "folia-sidecar.exe"))
    assert install_dir() == (tmp_path / "Folia").resolve()


def test_ssrf_guard_and_redirect_validation(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert asyncio.run(metadata.is_safe_public_url("file:///etc/passwd")) is False
    assert asyncio.run(metadata.is_safe_public_url("http://127.0.0.1:8765/api/health")) is False
    assert asyncio.run(metadata.is_safe_public_url("http://169.254.169.254/latest/meta-data/")) is False
    assert asyncio.run(metadata.is_safe_public_url("http://localhost/secret.pdf")) is False
    assert asyncio.run(metadata.is_safe_public_url("http://printer.local/doc.pdf")) is False

    def fake_private_dns(host: str, port: Any, type: int = 0) -> list[Any]:
        if "private" in host:
            return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.5", 0))]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_private_dns)
    assert asyncio.run(metadata.is_safe_public_url("https://private.example.org/a.pdf")) is False
    assert asyncio.run(metadata.is_safe_public_url("https://public.example.org/a.pdf")) is True

    # Redirect from public URL to loopback must be blocked
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        if req.url.host == "public.example.org" and req.url.path == "/redir.pdf":
            return httpx.Response(302, headers={"location": "http://127.0.0.1:8765/secret.pdf"})
        if req.url.host == "public.example.org" and req.url.path == "/good.pdf":
            return httpx.Response(200, content=b"%PDF-1.4\nhello world\n")
        return httpx.Response(500, text="should never reach internal host")

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        metadata.httpx,
        "AsyncClient",
        lambda *a, **kw: real_client(*a, **{**kw, "transport": transport}),
    )

    out_bad = tmp_path / "blocked.pdf"
    assert asyncio.run(metadata.download_pdf("https://public.example.org/redir.pdf", out_bad)) is False
    assert not out_bad.exists()
    assert seen == ["https://public.example.org/redir.pdf"]

    out_good = tmp_path / "ok.pdf"
    assert asyncio.run(metadata.download_pdf("https://public.example.org/good.pdf", out_good)) is True
    assert out_good.read_bytes().startswith(b"%PDF")


def test_anthropic_404_model_fallback_complete_and_stream(monkeypatch: pytest.MonkeyPatch) -> None:
    providers._ANTHROPIC_MODELS_CACHE.clear()
    recorded: list[tuple[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        if req.method == "GET" and req.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={"data": [{"id": "claude-sonnet-4-6"}, {"id": "claude-haiku-4-5"}]},
            )
        body = json.loads(req.content.decode("utf-8"))
        model = body["model"]
        recorded.append((model, "stream" if body.get("stream") else "complete"))
        if model == "claude-sonnet-5-6":
            return httpx.Response(404, json={"error": {"message": "model not found"}})
        if body.get("stream"):
            sse = (
                'event: message_start\ndata: {"type":"message_start","message":{"usage":{"input_tokens":10}}}\n\n'
                'event: content_block_delta\ndata: {"type":"content_block_delta","delta":{"type":"text_delta","text":"Fallback ok"}}\n\n'
                'event: message_delta\ndata: {"type":"message_delta","usage":{"output_tokens":3}}\n\n'
                'event: message_stop\ndata: {"type":"message_stop"}\n\n'
            )
            return httpx.Response(200, text=sse, headers={"content-type": "text/event-stream"})
        return httpx.Response(
            200,
            json={
                "model": model,
                "content": [{"type": "text", "text": "Recovered answer"}],
                "usage": {"input_tokens": 12, "output_tokens": 4},
            },
        )

    transport = httpx.MockTransport(handler)
    real_client = httpx.AsyncClient
    monkeypatch.setattr(
        providers.httpx,
        "AsyncClient",
        lambda *a, **kw: real_client(*a, **{**kw, "transport": transport}),
    )

    router = LLMRouter(
        {
            "providers": {
                "anthropic": {
                    "enabled": True,
                    "api_key": "sk-ant-fallback-test-0001",
                    "default_model": "claude-sonnet-5-6",
                }
            }
        }
    )

    resp = asyncio.run(router.complete(system="sys", prompt="hi", profile="balanced"))
    assert resp is not None
    assert resp.text == "Recovered answer"
    assert resp.model == "claude-sonnet-4-6"

    async def run_stream() -> tuple[str, str]:
        res = router.stream_complete(system="sys", prompt="hi", profile="balanced")
        assert res is not None
        _prov, mdl, deltas = res
        chunks = [c async for c in deltas]
        return mdl, "".join(chunks)

    stream_model, stream_text = asyncio.run(run_stream())
    assert stream_text == "Fallback ok"
    assert stream_model == "claude-sonnet-5-6"  # initial chosen model; inner retry succeeded
    assert ("claude-sonnet-4-6", "complete") in recorded
    assert ("claude-sonnet-4-6", "stream") in recorded


def test_delete_project_cleans_managed_files_and_preserves_custom_bib(
    client: TestClient, tmp_path: Path
) -> None:
    repo = Repository(client.app.state.db) if hasattr(client.app.state, "db") else None
    from backend.db.database import get_db

    repo = repo or Repository(get_db())
    data_root = repo.db.db_path.parent

    # Managed .bib inside <data_dir>/bib
    p_managed = repo.create_project(ProjectCreate(name="Managed Proj"))
    proj_dir = data_root / "papers" / p_managed.id
    proj_dir.mkdir(parents=True, exist_ok=True)
    pdf_file = proj_dir / "sample.pdf"
    pdf_file.write_bytes(b"%PDF-1.4\n")
    paper = repo.create_paper(
        paper_id="paper-clean-1",
        project_id=p_managed.id,
        title="Cleanup Paper",
        authors=["Ada"],
        year=2025,
        doi="",
        arxiv_id="",
        venue="",
        abstract="",
        csl_json={},
        file_path=str(pdf_file),
        short_summary="",
        page_count=1,
        parsed_markdown="",
    )
    fig_dir = data_root / "papers" / f"{paper.id}_figures"
    fig_dir.mkdir(parents=True, exist_ok=True)
    (fig_dir / "fig_1_p1.png").write_bytes(b"png")
    managed_bib = Path(p_managed.bib_export_path)
    managed_bib.parent.mkdir(parents=True, exist_ok=True)
    managed_bib.write_text("@article{a,}", encoding="utf-8")

    r1 = client.delete(f"/api/projects/{p_managed.id}")
    assert r1.status_code == 200
    assert not pdf_file.exists()
    assert not proj_dir.exists()
    assert not fig_dir.exists()
    assert not managed_bib.exists()

    # External custom .bib outside <data_dir>/bib must NOT be deleted
    ext_bib = tmp_path / "my_custom.bib"
    ext_bib.write_text("@article{keep,}", encoding="utf-8")
    p_custom = repo.create_project(ProjectCreate(name="Custom Bib", bib_export_path=str(ext_bib)))
    r2 = client.delete(f"/api/projects/{p_custom.id}")
    assert r2.status_code == 200
    assert ext_bib.exists()


def test_shared_pymupdf_lock() -> None:
    assert figures.PYMUPDF_LOCK is parser.PYMUPDF_LOCK
    assert figures._LOCK is parser.PYMUPDF_LOCK
