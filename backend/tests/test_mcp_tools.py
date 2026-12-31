"""Runs every MCP tool the way an agent does, and the rules on who may do what."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.agent.auth import AgentPrincipal, generate_token, use_principal
from backend.agent.runs import get_run_engine
from backend.db.database import Database, set_db
from backend.db.models import AgentRunCreate
from backend.db.repositories import Repository
from backend.main import create_app
from backend.mcp.server import MCP_TOOLS_MANIFEST

SENTENCE = "The proposed controller reduced energy use by 18.4 percent across twelve office buildings."


def _pdf(path: Path, title: str = "Model Predictive Control of Office Buildings") -> Path:
    doc = pymupdf.open()
    pages = [
        f"{title}\n\nAda Marsh, Ion Petrescu\n\nAbstract\nWe study heating control with forecasts of the weather and "
        "of the occupancy of each room.\n\n1. Introduction\nBuildings use a large share of all the energy that is "
        "produced, and most of it heats or cools rooms.\n",
        "2. Method\nWe set the prediction horizon to 24 hours and solve a quadratic program every fifteen minutes.\n"
        "The model has 14 states and is identified from two weeks of data.\n",
        f"3. Results\n{SENTENCE}\nComfort violations did not increase during the trial, which lasted four months.\n",
    ]
    for text in pages:
        page = doc.new_page()
        page.insert_textbox(pymupdf.Rect(54, 54, 540, 760), text, fontsize=11)
    page = doc[2]
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 240))
    pix.set_rect(pix.irect, (40, 110, 200))
    page.insert_image(pymupdf.Rect(80, 300, 480, 540), pixmap=pix)
    page.insert_text((80, 560), "Figure 1: Energy use per building before and after the trial.", fontsize=10)
    doc.save(str(path))
    doc.close()
    return path


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    inst = Database(tmp_path / "folia.db")
    set_db(inst)
    return inst


@pytest.fixture()
def client(db: Database) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture()
def paper(client: TestClient, tmp_path: Path) -> dict[str, Any]:
    project = client.get("/api/projects").json()[0]["id"]
    with open(_pdf(tmp_path / "in.pdf"), "rb") as f:
        r = client.post(
            f"/api/projects/{project}/papers/upload",
            files={"file": ("in.pdf", f, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    assert r.status_code == 200, r.text
    return r.json()


def _bridge_token(db: Database) -> str:
    return json.loads((db.db_path.parent / "bridge.json").read_text(encoding="utf-8"))["token"]


def _token(db: Database, *scopes: str) -> str:
    raw, prefix, digest = generate_token()
    Repository(db).create_agent_token(
        name=f"bot-{'-'.join(scopes)}", token_prefix=prefix, token_hash=digest, scopes=list(scopes), daily_budget_usd=1.0
    )
    return raw


class Agent:
    def __init__(self, client: TestClient, token: str) -> None:
        self.client, self.token, self.called = client, token, set[str]()

    def rpc(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        r = self.client.post(
            "/mcp",
            headers={
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {self.token}",
                "X-Folia-Client": "tester",
            },
            json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
        )
        assert r.status_code == 200, r.text
        return r.json()["result"]

    def raw(self, tool: str, **arguments: Any) -> dict[str, Any]:
        self.called.add(tool)
        return self.rpc("tools/call", {"name": tool, "arguments": arguments})

    def __call__(self, tool: str, **arguments: Any) -> dict[str, Any]:
        result = self.raw(tool, **arguments)
        assert not result.get("isError"), result
        return json.loads(result["content"][0]["text"])

    def error(self, tool: str, **arguments: Any) -> str:
        result = self.raw(tool, **arguments)
        assert result.get("isError") is True, result
        return result["content"][0]["text"]


FOUND = {
    "title": "Occupancy Forecasts for Heating",
    "authors": ["R. Quill"],
    "year": 2024,
    "doi": "10.1234/heat.1",
    "arxiv_id": "",
    "open_access": True,
}


@pytest.fixture()
def offline(monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """Academic services that answer without the network."""
    state: dict[str, Any] = {"candidates": [FOUND], "status": {"openalex": {"status": "ok", "count": 1, "message": ""}}}

    async def search(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"candidates": state["candidates"], "source_status": state["status"]}

    async def graph(*_a: Any, **_k: Any) -> dict[str, Any]:
        return {"source": "openalex", "candidates": [FOUND]}

    async def crossref(_self: Any, path: str, _params: Any = None) -> dict[str, Any] | None:
        if "retracted" in path:
            return {
                "title": ["A Withdrawn Study"],
                "DOI": "10.1234/retracted",
                "updated-by": [{"type": "retraction", "DOI": "10.1234/notice", "updated": {"date-parts": [[2023, 5, 1]]}}],
            }
        return None if path.startswith("works/") else {"items": []}

    async def nowhere(*_a: Any, **_k: Any) -> Any:
        return None

    async def nothing(*_a: Any, **_k: Any) -> list[Any]:
        return []

    monkeypatch.setattr("backend.agent.service.discover_search_papers", search)
    monkeypatch.setattr("backend.research.review_log.search_papers", search)
    monkeypatch.setattr("backend.agent.service.discover_explore_graph", graph)
    monkeypatch.setattr("backend.research.references._Lookup.crossref", crossref)
    monkeypatch.setattr("backend.research.references._Lookup.registered_elsewhere", nowhere)
    monkeypatch.setattr("backend.research.references.search_openalex", nothing)
    monkeypatch.setattr("backend.research.references.search_arxiv", nothing)
    return state


def test_every_tool_works(client: TestClient, db: Database, paper: dict[str, Any], offline: Any, tmp_path: Path) -> None:
    ask = Agent(client, _bridge_token(db))
    pid, project = paper["id"], paper["project_id"]

    assert ask("list_projects")["projects"][0]["papers"] == 1
    listed = ask("list_papers", project_id=project)
    assert listed["total"] == 1 and len(json.dumps(listed)) < 1500
    assert ask("list_papers", query="nobody wrote this")["papers"] == []

    hit = ask("search_papers", query="energy use reduced in office buildings", project_id=project)["passages"][0]
    assert hit["page_number"] == 3 or hit.get("page_end") == 3
    outline = ask("get_paper_section", paper_id=pid)
    key = outline["sections"][-1]["section_key"]
    assert "content" in ask("get_paper_section", paper_id=pid, section_key=key)

    assert ask("get_reading_context")["paper"] is None
    client.post("/api/reading-context", json={"paper_id": pid, "page": 3, "selected_text": "Comfort violations"})
    reading = ask("get_reading_context")
    assert (reading["paper"]["paper_id"], reading["page"], reading["selected_text"]) == (pid, 3, "Comfort violations")

    assert ask("inspect_figure", paper_id=pid)["count"] == 1
    picture = ask.raw("inspect_figure", paper_id=pid, figure_number=1)
    assert [b["type"] for b in picture["content"]] == ["text", "image"]
    assert "base64" not in picture["content"][0]["text"]

    found = ask("find_evidence", claim="The controller saved energy", counter_claim="Energy use did not change")
    best = next(p for p in found["passages"] if "18.4 percent" in p["quote"])
    assert best["literal"] is True and best["page"] == 3

    checked = ask(
        "check_quotes",
        quotes=[
            {"paper_id": pid, "quote": SENTENCE, "page": 3},
            {"paper_id": pid, "quote": SENTENCE, "page": 1},
            {"paper_id": pid, "quote": "The controller reduced energy use by 40 percent in hospitals."},
            {"paper_id": "nope", "quote": SENTENCE},
        ],
    )["results"]
    assert [r["status"] for r in checked] == ["literal", "wrong_page", "not_found", "unknown_paper"]

    refs = ask("check_references", references=["10.1234/retracted", "10.9999/invented"])
    assert refs["results"][0]["retraction"] and refs["results"][1]["status"] == "not_found"
    assert ask("list_paper_alerts")["alerts"] == []

    out = ask("discover_literature", query="occupancy heating", log_to_project=project)
    assert out["review_log"]["new_in_this_review"] == 1
    assert ask("snowball_citations", paper_ref="10.1234/heat.1")["candidates"][0]["doi"] == "10.1234/heat.1"

    log = ask("review_log", action="summary", project_id=project)
    assert log["counts"]["undecided"] == 1
    ask("review_log", action="decide", project_id=project, title=FOUND["title"], identifier=FOUND["doi"],
        decision="exclude", reason="No field trial")
    again = ask("review_log", action="repeat_search", project_id=project, search_id=log["searches"][0]["id"])
    assert again["new_count"] == 0
    exported = ask("review_log", action="export", project_id=project)["content"]
    assert "Excluded: 1" in exported and "No field trial" in exported

    table = ask("extraction_table", action="create", project_id=project, columns=[{"label": "Saving"}, {"label": "Cost"}])
    passages = ask("extraction_table", action="passages", table_id=table["id"], paper_id=pid)
    assert [c["column"] for c in passages["columns"]] == ["saving", "cost"]
    filled = ask(
        "extraction_table", action="fill", table_id=table["id"],
        cells=[
            {"paper_id": pid, "column": "Saving", "value": "18.4 %", "quote": SENTENCE},
            {"paper_id": pid, "column": "cost", "value": "12 euros", "quote": "The system costs twelve euros per room."},
        ],
    )
    assert filled["saved"] == 1 and "not printed" in filled["rejected"][0]["why"]
    ask("extraction_table", action="fill", table_id=table["id"],
        cells=[{"paper_id": pid, "column": "cost", "value": "not_reported"}])
    cells = ask("extraction_table", action="get", table_id=table["id"])["rows"][0]["cells"]
    assert cells["saving"]["page"] == 3 and cells["cost"]["status"] == "not_reported"
    assert "18.4 % (p. 3)" in ask("extraction_table", action="export", table_id=table["id"])["content"]
    assert len(ask("extraction_table", action="list", project_id=project)["tables"]) == 1

    assert ask("pin_block_to_living_paper", paper_id=pid, title="Note", markdown_content="Text")["review_status"] == "pending"
    assert ask("studio_artifact", paper_id=pid, kind="architecture", prompt="Overview")["id"]
    assert ask("extract_algorithm_spec", paper_id=pid)["artifact_id"]
    assert "@" in ask("export_bibtex", project_id=project)["bibtex"]
    other = _pdf(tmp_path / "other.pdf", "Radiant Floors in Schools")
    imported = ask("import_paper", project_id=project, identifier=str(other))
    assert imported["has_full_text"] is True

    run = ask("manage_agent_run", action="start", kind="claim_verification", goal="Energy use fell")
    assert ask("manage_agent_run", action="status", run_id=run["run_id"])["run"]["id"] == run["run_id"]
    assert ask("manage_agent_run", action="list")["runs"]
    ask("manage_agent_run", action="cancel", run_id=run["run_id"])

    assert ask.called == set(MCP_TOOLS_MANIFEST), "a tool is not covered by this test"


def test_tools_describe_themselves(client: TestClient, db: Database) -> None:
    tools = Agent(client, _bridge_token(db)).rpc("tools/list")["tools"]
    assert {t["name"] for t in tools} == set(MCP_TOOLS_MANIFEST)
    for tool in tools:
        assert tool["annotations"]["title"] and "readOnlyHint" in tool["annotations"]
        assert "outputSchema" not in tool
        for name, spec in tool["inputSchema"]["properties"].items():
            assert spec.get("description"), f"{tool['name']}.{name} has no description"
    assert len(json.dumps(tools)) < 26_000


def test_errors_are_errors_and_say_what_to_do(client: TestClient, db: Database, offline: Any) -> None:
    ask = Agent(client, _bridge_token(db))
    assert "list_papers" in ask.error("get_paper_section", paper_id="nope")
    assert "list_projects" in ask.error("import_paper", project_id="nope", identifier="10.1/x")
    offline["candidates"] = []
    offline["status"] = {"openalex": {"status": "rate_limited", "count": 0, "message": "quota used up"}}
    message = ask.error("discover_literature", query="anything")
    assert "quota used up" in message and "says nothing about what exists" in message
    # The user's AI provider costs money: off for agents until the user allows it.
    Repository(db).update_settings({"providers": {"anthropic": {"enabled": True, "api_key": "sk-test-offline"}}})
    assert "spend_llm" in ask.error("extraction_table", action="fill_with_folia_ai", table_id="x")


@pytest.mark.parametrize("open_access", [True, False])
def test_importing_needs_no_paid_ai(
    client: TestClient, db: Database, offline: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, open_access: bool
) -> None:
    """With an AI provider set up that agents may not use, a DOI still becomes a paper."""
    ask = Agent(client, _bridge_token(db))
    project = client.get("/api/projects").json()[0]["id"]
    Repository(db).update_settings({"providers": {"anthropic": {"enabled": True, "api_key": "sk-test-offline"}}})
    abstract = "Rooms are heated before people arrive. The forecast uses badge data."
    offline["candidates"] = [{**FOUND, "abstract": abstract, "pdf_urls": ["https://example.org/a.pdf"]}]
    pdf = _pdf(tmp_path / "remote.pdf", FOUND["title"]).read_bytes()

    async def download(_url: str, target: Path) -> bool:
        if open_access:
            target.write_bytes(pdf)
        return open_access

    monkeypatch.setattr("backend.discover.service.download_pdf", download)
    out = ask("import_paper", project_id=project, identifier=FOUND["doi"])
    assert out["title"] == FOUND["title"] and out["has_full_text"] is open_access
    saved = Repository(db).get_paper(out["paper_id"])
    expected = "We study heating control" if open_access else "Rooms are heated"  # the abstract, in the PDF or registry
    assert saved and saved.short_summary.startswith(expected)
    assert Repository(db).get_usage_summary()["totals"]["calls"] == 0


@pytest.mark.parametrize("local", [True, False])
def test_failed_import_leaves_no_file(
    client: TestClient, db: Database, offline: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, local: bool
) -> None:
    ask = Agent(client, _bridge_token(db))
    project = client.get("/api/projects").json()[0]["id"]
    source = _pdf(tmp_path / "mine.pdf", "Radiant Floors in Schools")

    def full_disk(*_a: Any, **_k: Any) -> Any:
        raise OSError("disk full")

    async def download(_url: str, target: Path) -> bool:
        target.write_bytes(source.read_bytes())
        return True

    offline["candidates"] = [{**FOUND, "pdf_urls": ["https://example.org/a.pdf"]}]
    monkeypatch.setattr("backend.discover.service.download_pdf", download)
    monkeypatch.setattr(Repository, "create_paper", full_disk)
    ask.error("import_paper", project_id=project, identifier=str(source) if local else FOUND["doi"])
    assert list((db.db_path.parent / "papers").rglob("*.pdf")) == []
    assert source.is_file(), "the user's own file must stay"


def test_permissions_are_those_of_the_token(client: TestClient, db: Database, paper: dict[str, Any]) -> None:
    reader = Agent(client, _token(db, "read"))
    assert reader("list_papers")["total"] == 1
    for tool, args in (
        ("discover_literature", {"query": "xx"}),
        ("pin_block_to_living_paper", {"paper_id": paper["id"], "title": "a", "markdown_content": "b"}),
        ("extraction_table", {"action": "create", "project_id": paper["project_id"]}),
        ("review_log", {"action": "decide", "project_id": paper["project_id"], "title": "a", "decision": "maybe"}),
        ("manage_agent_run", {"action": "start", "goal": "x"}),
    ):
        assert "permission" in reader.error(tool, **args)


@pytest.mark.asyncio
async def test_runs_cannot_do_more_than_their_caller(client: TestClient, db: Database, paper: dict[str, Any]) -> None:
    finder = Agent(client, _token(db, "read", "discover"))
    ingest = {"kind": "batch_ingest", "goal": "x", "project_id": paper["project_id"], "params": {"identifiers": ["10.1/x"]}}
    refused = client.post("/api/agent/runs", headers={"Authorization": f"Bearer {finder.token}"}, json=ingest)
    assert refused.status_code == 403

    # Past that check, the run itself still has only its caller's permissions.
    caller = AgentPrincipal(actor_type="agent", name="finder", scopes=frozenset({"read", "discover"}))
    with use_principal(caller):
        run_id = get_run_engine(db).start_run(AgentRunCreate(**ingest)).id
    for _ in range(100):
        run = Repository(db).get_agent_run(run_id)
        if run and run.status not in ("queued", "running"):
            break
        await asyncio.sleep(0.02)
    assert run and run.status == "failed" and "write" in run.error_message

    # Not even an agent with every permission can approve on the user's behalf.
    everything = _token(db, "read", "discover", "write", "spend_llm")
    r = client.post(f"/api/agent/runs/{run_id}/approve", headers={"Authorization": f"Bearer {everything}"})
    assert r.status_code == 403
    assert client.post(f"/api/agent/runs/{run_id}/approve").status_code == 200  # the app itself
    assert get_run_engine(db)


def test_only_this_computer(client: TestClient, db: Database) -> None:
    assert client.get("/api/projects", headers={"Host": "evil.example"}).status_code == 403
    assert client.get("/api/projects", headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.get("/api/projects", headers={"Origin": "null"}).status_code == 403
    assert client.get("/api/projects", headers={"Origin": "http://tauri.localhost"}).status_code == 200
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "TOKEN_REQUIRED"


def test_user_decides_what_local_agents_do(client: TestClient, db: Database, paper: dict[str, Any]) -> None:
    ask = Agent(client, _bridge_token(db))
    client.post("/api/reading-context", json={"paper_id": paper["id"], "page": 1})
    current = client.get("/api/settings").json()["agent_security"]
    r = client.patch(
        "/api/settings",
        json={"agent_security": {**current, "local_agent_scopes": ["read"], "share_reading_context": False}},
    )
    assert r.status_code == 200, r.text
    assert "permission" in ask.error("import_paper", project_id=paper["project_id"], identifier="10.1/x")
    assert ask("get_reading_context")["shared"] is False
    # The token in bridge.json is not one that the user made, so it is not listed as such.
    assert client.get("/api/agent/tokens").json() == []


def test_bridge_cache_lists_the_same_tools(client: TestClient, db: Database) -> None:
    cache = json.loads((db.db_path.parent / "mcp-cache.json").read_text(encoding="utf-8"))
    live = Agent(client, _bridge_token(db)).rpc("tools/list")["tools"]
    assert cache["tools/list"]["tools"] == live
    assert cache["initialize"]["instructions"]
