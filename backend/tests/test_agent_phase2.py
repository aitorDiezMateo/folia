from __future__ import annotations

import asyncio
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.agent.runs import get_run_engine
from backend.db.database import Database, set_db
from backend.db.models import AgentRunCreate
from backend.db.repositories import Repository
from backend.main import create_app
from backend.sdk import LocalFoliaClient


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    inst = Database(tmp_path / "folia.db", embedding_dim=384)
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
        "Adaptive Forecasting Network\n\n"
        "Jane Doe, John Smith\n\n"
        "Abstract\n"
        "An adaptive hybrid network reduces RMSE by 18.4% on commercial load forecasting.\n\n"
        "1. Methodology\n"
        "Training uses lr=0.001, batch_size=64, epochs=50, dropout=0.2.\n"
    )
    page.insert_text((54, 72), text, fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


def _upload(client: TestClient, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    proj_id = client.get("/api/projects").json()[0]["id"]
    pdf = _sample_pdf(tmp_path / "forecast.pdf")
    with open(pdf, "rb") as f:
        r = client.post(
            f"/api/projects/{proj_id}/papers/upload",
            files={"file": ("forecast.pdf", f, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    assert r.status_code == 200
    return proj_id, r.json()


def test_agent_token_and_review_routes(client: TestClient, tmp_path: Path) -> None:
    _, paper = _upload(client, tmp_path)
    paper_id = paper["id"]

    # Token CRUD via UI routes
    tok_res = client.post(
        "/api/agent/tokens",
        json={"name": "claude-code", "scopes": ["read", "discover"], "daily_budget_usd": 1.5},
    )
    assert tok_res.status_code == 200
    tok = tok_res.json()
    assert tok["token"].startswith("folia_tok_")
    listed = client.get("/api/agent/tokens").json()
    assert len(listed) == 1
    assert "token" not in listed[0]  # plaintext never returned again

    # Agent creates a pending block via MCP tool -> appears in pending-reviews
    from backend.mcp.server import pin_block_to_living_paper

    blk = pin_block_to_living_paper(paper_id, "Agent Check", "RMSE dropped 18.4%.")
    assert blk["block_type"] == "pinned_qa"

    pending = client.get("/api/agent/pending-reviews").json()
    assert pending["count"] == 1
    assert pending["items"][0]["target_id"] == blk["id"]

    rev = client.post(
        f"/api/agent/reviews/living_block/{blk['id']}", json={"decision": "accept"}
    )
    assert rev.status_code == 200
    assert rev.json()["decision"] == "accepted"
    assert client.get("/api/agent/pending-reviews").json()["count"] == 0

    audit = client.get("/api/agent/audit").json()
    assert any(a["action"] == "review_accept" for a in audit)

    assert client.delete(f"/api/agent/tokens/{tok['id']}").json() == {"revoked": True}


@pytest.mark.asyncio
async def test_autonomous_runs_approval_cancel_and_claim_verify(
    db: Database, client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    proj_id, paper = _upload(client, tmp_path)
    paper_id = paper["id"]
    engine = get_run_engine(db)

    # 1. Mocked literature_survey with requires_approval pauses then resumes cleanly
    async def fake_discover(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "query": "load forecasting",
            "mode": "keyword",
            "total": 1,
            "candidates": [
                {"title": "Found Paper", "doi": "10.1000/test", "identifier": "10.1000/test", "in_library": True}
            ],
            "source_status": {},
        }

    monkeypatch.setattr("backend.agent.runs.discover_literature_compact", fake_discover)
    run = engine.start_run(
        AgentRunCreate(
            kind="literature_survey",
            goal="Survey load forecasting",
            project_id=proj_id,
            requires_approval=True,
            params={"query": "load forecasting", "mode": "keyword"},
        )
    )
    paused = await engine.wait_for_run(run.id, timeout=5.0)
    assert paused and paused.status == "paused_for_approval"
    assert paused.checkpoint["candidates"][0]["title"] == "Found Paper"

    engine.approve_run(run.id)
    done = await engine.wait_for_run(run.id, timeout=5.0)
    assert done and done.status == "completed"
    assert done.result["candidate_count"] == 1
    events = Repository(db).list_agent_events(run.id)
    ev_types = [e.event_type for e in events]
    assert "paused_for_approval" in ev_types
    assert "approved" in ev_types
    assert "completed" in ev_types

    # 2. claim_verification runs offline returning grounded evidence
    ver_run = engine.start_run(
        AgentRunCreate(
            kind="claim_verification",
            goal="RMSE reduced by 18.4%",
            project_id=proj_id,
            paper_id=paper_id,
        )
    )
    ver_done = await engine.wait_for_run(ver_run.id, timeout=5.0)
    assert ver_done and ver_done.status == "completed"
    assert len(ver_done.result["evidence"]) >= 1

    # 3. paper_deep_analysis creates a pending Studio artifact
    dep_run = engine.start_run(
        AgentRunCreate(
            kind="paper_deep_analysis",
            goal="Audit assumptions",
            project_id=proj_id,
            paper_id=paper_id,
            params={"artifact_kind": "reviewer2"},
        )
    )
    dep_done = await engine.wait_for_run(dep_run.id, timeout=5.0)
    assert dep_done and dep_done.status == "completed"
    assert dep_done.result["artifact"]["review_status"] == "pending"

    # 4. cancel_run transitions a queued run to cancelled
    repo = Repository(db)
    orphan = repo.create_agent_run(kind="sota_synthesis", goal="Cancel me", project_id=proj_id)
    cancelled = engine.cancel_run(orphan.id)
    assert cancelled and cancelled.status == "cancelled"

    # 5. HTTP list & get work
    http_list = client.get("/api/agent/runs").json()
    assert len(http_list) >= 4
    assert client.get(f"/api/agent/runs/{ver_run.id}").status_code == 200

    await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_local_python_sdk_workflow(db: Database, client: TestClient, tmp_path: Path) -> None:
    proj_id, paper = _upload(client, tmp_path)
    paper_id = paper["id"]
    sdk = LocalFoliaClient(db.db_path)
    assert len(sdk.list_projects()) == 1
    assert len(sdk.list_papers(proj_id)) == 1
    outline = sdk.get_paper_outline(paper_id)
    assert outline["paper_id"] == paper_id
    hits = await sdk.search("commercial load forecasting RMSE", project_id=proj_id)
    assert len(hits) >= 1
    assert hits[0]["content_trust"] == "untrusted_document"
    bib = sdk.export_bibtex(project_id=proj_id)
    assert bib["entries"] == 1
    assert "Adaptive" in bib["bibtex"]
