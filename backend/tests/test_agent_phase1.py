from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.agent.auth import (
    AgentPrincipal,
    generate_token,
    hash_token,
    make_agent_router,
    use_principal,
)
from backend.cli import main as cli_main
from backend.db.database import Database, set_db
from backend.db.repositories import Repository
from backend.llm.providers import BudgetExceededError
from backend.main import create_app


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    inst = Database(tmp_path / "folia.db")
    set_db(inst)
    return inst


@pytest.fixture()
def client(db: Database) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _sample_pdf(path: Path) -> Path:
    doc = pymupdf.open()
    page = doc.new_page()
    text = (
        "Scalable Transformer Attention\n\n"
        "Alice Researcher, Bob Engineer\n\n"
        "Abstract\n"
        "This paper proposes a linear-time attention mechanism achieving 94.2% accuracy.\n\n"
        "1. Introduction\n"
        "Standard attention scales quadratically with sequence length n^2.\n\n"
        "2. Methodology\n"
        "We set learning rate lr=1e-4, batch_size=32, dropout=0.1, d_model=512.\n"
    )
    page.insert_text((54, 72), text, fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


def _upload(client: TestClient, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    proj_id = client.get("/api/projects").json()[0]["id"]
    pdf = _sample_pdf(tmp_path / "sample_agent.pdf")
    with open(pdf, "rb") as f:
        r = client.post(
            f"/api/projects/{proj_id}/papers/upload",
            files={"file": ("sample_agent.pdf", f, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    assert r.status_code == 200, r.text
    return proj_id, r.json()


def _mcp_post(
    client: TestClient,
    payload: dict[str, Any],
    *,
    session_id: str | None = None,
    headers: dict[str, str] | None = None,
) -> Any:
    hdrs = {
        "Accept": "application/json, text/event-stream",
        "Content-Type": "application/json",
    }
    if session_id:
        hdrs["mcp-session-id"] = session_id
    if headers:
        hdrs.update(headers)
    return client.post("/mcp", headers=hdrs, json=payload)


def _mcp_init(client: TestClient, headers: dict[str, str] | None = None) -> str:
    r = _mcp_post(
        client,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "pytest-agent", "version": "1.0"},
            },
        },
        headers=headers,
    )
    assert r.status_code == 200, r.text
    # Every call stands on its own, so a restart of Folia does not break a connected agent.
    assert "mcp-session-id" not in r.headers
    return ""


def _local_agent(db: Database) -> dict[str, str]:
    """What the bridge sends: the token of ``bridge.json``."""
    bridge = json.loads((db.db_path.parent / "bridge.json").read_text(encoding="utf-8"))
    return {"Authorization": f"Bearer {bridge['token']}", "X-Folia-Client": "pytest-agent"}


def test_agent_token_auth_scoping_and_settings_block(client: TestClient, db: Database) -> None:
    repo = Repository(db)
    raw, prefix, digest = generate_token()
    assert digest == hash_token(raw)
    tok = repo.create_agent_token(
        name="readonly-bot",
        token_prefix=prefix,
        token_hash=digest,
        scopes=["read"],
        daily_budget_usd=0.5,
    )

    # Reading projects works with valid bearer token
    r_ok = client.get("/api/projects", headers={"Authorization": f"Bearer {raw}"})
    assert r_ok.status_code == 200

    # Mutating settings or deleting usage or touching tokens is strictly forbidden (403)
    for method, url in (
        ("PATCH", "/api/settings"),
        ("DELETE", "/api/usage"),
        ("GET", "/api/agent/tokens"),
    ):
        resp = client.request(
            method, url, headers={"Authorization": f"Bearer {raw}"}, json={}
        )
        assert resp.status_code == 403, f"{method} {url} -> {resp.status_code}"
        assert resp.json()["error"]["code"] == "FORBIDDEN_FOR_AGENT"

    # Invalid token rejected (401)
    r_bad = client.get("/api/projects", headers={"Authorization": "Bearer folia_tok_wrong"})
    assert r_bad.status_code == 401
    assert r_bad.json()["error"]["code"] == "INVALID_TOKEN"

    # Revoked token rejected (401)
    assert repo.revoke_agent_token(tok.id) is True
    r_rev = client.get("/api/projects", headers={"Authorization": f"Bearer {raw}"})
    assert r_rev.status_code == 401


def test_agent_budget_and_spend_scope_guard(db: Database) -> None:
    repo = Repository(db)
    repo.update_settings(
        {
            "providers": {
                "anthropic": {
                    "enabled": True,
                    "api_key": "sk-test-offline",
                    "default_model": "claude-sonnet-5-6",
                }
            }
        }
    )
    # Without spend_llm scope, budget_guard blocks paid providers immediately.
    no_spend = AgentPrincipal(actor_type="agent", name="cheap-bot", scopes=frozenset({"read"}))
    with use_principal(no_spend):
        router = make_agent_router(repo, operation="test")
        with pytest.raises(BudgetExceededError, match="spend_llm"):
            router.budget_guard("anthropic")  # type: ignore[misc]

    # With spend_llm scope and exceeded daily spend, guard blocks paid calls.
    repo.record_llm_usage(
        operation="test",
        provider="anthropic",
        model="claude-sonnet-5-6",
        input_tokens=1000,
        output_tokens=500,
        estimated_cost_usd=1.25,
        actor_type="agent",
        actor_name="spend-bot",
    )
    summary = repo.get_usage_summary()
    assert any(a["actor_type"] == "agent" for a in summary["by_actor"])
    capped = AgentPrincipal(
        actor_type="agent",
        name="spend-bot",
        scopes=frozenset({"read", "spend_llm"}),
        daily_budget_usd=1.0,
    )
    with use_principal(capped):
        router = make_agent_router(repo, operation="test")
        with pytest.raises(BudgetExceededError, match="daily budget"):
            router.budget_guard("anthropic")  # type: ignore[misc]


def test_mcp_streamable_http_full_surface(client: TestClient, db: Database, tmp_path: Path) -> None:
    proj_id, paper = _upload(client, tmp_path)
    paper_id = paper["id"]

    # Info endpoint exposes MCP 2.0 metadata
    info = client.get("/api/mcp/info").json()
    assert info["protocol"] == "mcp-2.0"
    assert info["streamable_http_url"].endswith("/mcp")
    assert "discover_literature" in info["tools"]
    assert "folia://projects" in info["resources"]
    assert "literature_review" in info["prompts"]

    client.headers.update(_local_agent(db))
    sid = _mcp_init(client)

    # Tools
    r_tools = _mcp_post(client, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, session_id=sid)
    assert r_tools.status_code == 200
    tool_names = {t["name"] for t in r_tools.json()["result"]["tools"]}
    for expected in (
        "list_projects",
        "list_papers",
        "search_papers",
        "get_paper_section",
        "pin_block_to_living_paper",
        "discover_literature",
        "snowball_citations",
        "import_paper",
        "inspect_figure",
        "find_evidence",
        "check_quotes",
        "check_references",
        "extraction_table",
        "review_log",
        "studio_artifact",
        "export_bibtex",
    ):
        assert expected in tool_names

    # Resources & templates
    r_res = _mcp_post(client, {"jsonrpc": "2.0", "id": 3, "method": "resources/list"}, session_id=sid)
    assert r_res.status_code == 200
    res_uris = {r["uri"] for r in r_res.json()["result"]["resources"]}
    assert "folia://projects" in res_uris

    r_tmpl = _mcp_post(
        client, {"jsonrpc": "2.0", "id": 4, "method": "resources/templates/list"}, session_id=sid
    )
    assert r_tmpl.status_code == 200
    tmpl_uris = {r["uriTemplate"] for r in r_tmpl.json()["result"]["resourceTemplates"]}
    assert "folia://papers/{paper_id}/outline" in tmpl_uris

    r_read = _mcp_post(
        client,
        {
            "jsonrpc": "2.0",
            "id": 5,
            "method": "resources/read",
            "params": {"uri": f"folia://papers/{paper_id}/outline"},
        },
        session_id=sid,
    )
    assert r_read.status_code == 200
    outline = json.loads(r_read.json()["result"]["contents"][0]["text"])
    assert outline["paper_id"] == paper_id
    assert outline["content_trust"] == "untrusted_document"

    # Prompts
    r_prm = _mcp_post(client, {"jsonrpc": "2.0", "id": 6, "method": "prompts/list"}, session_id=sid)
    assert r_prm.status_code == 200
    prm_names = {p["name"] for p in r_prm.json()["result"]["prompts"]}
    assert "literature_review" in prm_names
    assert "verify_claim" in prm_names

    r_get_prm = _mcp_post(
        client,
        {
            "jsonrpc": "2.0",
            "id": 7,
            "method": "prompts/get",
            "params": {"name": "literature_review", "arguments": {"topic": "attention", "project_id": proj_id}},
        },
        session_id=sid,
    )
    assert r_get_prm.status_code == 200
    assert "attention" in r_get_prm.json()["result"]["messages"][0]["content"]["text"]

    # Tool calls: search + pin (creates pending agent review + audit row)
    r_call = _mcp_post(
        client,
        {
            "jsonrpc": "2.0",
            "id": 8,
            "method": "tools/call",
            "params": {
                "name": "pin_block_to_living_paper",
                "arguments": {
                    "paper_id": paper_id,
                    "title": "MCP Finding",
                    "markdown_content": "Linear attention avoids n^2.",
                },
            },
        },
        session_id=sid,
    )
    assert r_call.status_code == 200
    assert not r_call.json()["result"].get("isError")

    repo = Repository(db)
    pending = repo.list_pending_agent_reviews()
    assert len(pending) == 1
    assert pending[0]["created_by"] == "agent:pytest-agent"
    audit = repo.list_agent_audit()
    assert any(a.action == "pin_block" for a in audit)

    # Accept then reject lifecycle
    accepted = repo.review_living_block(pending[0]["target_id"], "accept")
    assert accepted and accepted["decision"] == "accepted"
    assert repo.list_pending_agent_reviews() == []

    # Export BibTeX tool (project + single paper)
    r_bib = _mcp_post(
        client,
        {
            "jsonrpc": "2.0",
            "id": 9,
            "method": "tools/call",
            "params": {"name": "export_bibtex", "arguments": {"project_id": proj_id}},
        },
        session_id=sid,
    )
    assert r_bib.status_code == 200
    assert "Scalable" in json.dumps(r_bib.json()["result"])

    r_bib_single = _mcp_post(
        client,
        {
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {"name": "export_bibtex", "arguments": {"paper_id": paper_id}},
        },
        session_id=sid,
    )
    assert r_bib_single.status_code == 200
    assert not r_bib_single.json()["result"].get("isError")
    assert "Scalable" in json.dumps(r_bib_single.json()["result"])

    # Without a token nothing answers
    del client.headers["Authorization"]
    r_unauth = _mcp_post(
        client,
        {
            "jsonrpc": "2.0",
            "id": 10,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "unauth", "version": "1.0"},
            },
        },
    )
    assert r_unauth.status_code == 401
    assert r_unauth.json()["error"]["code"] == "TOKEN_REQUIRED"


def test_cli_manifest_json_and_error_envelope(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    data_dir = str(tmp_path / "cli_data")
    # Manifest
    assert cli_main(["--agent-manifest"]) == 0
    manifest = json.loads(capsys.readouterr().out)
    assert manifest["ok"] is True
    assert "papers outline <id>" in manifest["data"]["workflow_tip"]

    # Projects list
    assert cli_main(["--data-dir", data_dir, "--json", "projects", "list"]) == 0
    projects = json.loads(capsys.readouterr().out)
    assert projects["ok"] is True
    assert len(projects["data"]) == 1

    # Import local PDF & inspect outline + error envelope for missing section
    pdf = _sample_pdf(tmp_path / "cli_paper.pdf")
    proj_id = projects["data"][0]["id"]
    assert cli_main(["--data-dir", data_dir, "--json", "papers", "import", proj_id, str(pdf)]) == 0
    imp = json.loads(capsys.readouterr().out)
    assert imp["ok"] is True
    paper_id = imp["data"]["paper"]["id"]

    assert cli_main(["--data-dir", data_dir, "--json", "papers", "outline", paper_id]) == 0
    outline = json.loads(capsys.readouterr().out)
    assert outline["ok"] is True
    assert outline["content_trust"] == "untrusted_document"

    assert cli_main(["--data-dir", data_dir, "--json", "papers", "section", paper_id, "does-not-exist"]) == 1
    err = json.loads(capsys.readouterr().out)
    assert err["ok"] is False
    assert err["error"]["code"] == "SECTION_NOT_FOUND"
    assert err["error"]["suggested_fix"]
