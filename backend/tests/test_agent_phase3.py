from __future__ import annotations

import asyncio
import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pymupdf
import pytest
from fastapi.testclient import TestClient

from backend.agent.auth import generate_token
from backend.cli import main as cli_main
from backend.db.database import Database, set_db
from backend.db.repositories import Repository
from backend.llm.providers import LLMResponse
from backend.main import create_app
from backend.mcp.server import extract_algorithm_spec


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
        "Attention Is All You Need\n\n"
        "Ashish Vaswani, Noam Shazeer\n\n"
        "Abstract\n"
        "We propose the Transformer dispensing with recurrence entirely.\n\n"
        "1. Methodology\n"
        "Scaled dot-product attention uses $$Attention(Q,K,V) = softmax(QK^T / sqrt(d_k))V$$.\n"
        "We train with lr=0.0001, batch_size=32, dropout=0.1, d_model=512, num_heads=8.\n"
    )
    page.insert_text((54, 72), text, fontsize=11)
    doc.save(str(path))
    doc.close()
    return path


def _upload(client: TestClient, tmp_path: Path) -> tuple[str, dict[str, Any]]:
    proj_id = client.get("/api/projects").json()[0]["id"]
    pdf = _sample_pdf(tmp_path / "transformer.pdf")
    with open(pdf, "rb") as f:
        r = client.post(
            f"/api/projects/{proj_id}/papers/upload",
            files={"file": ("transformer.pdf", f, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    assert r.status_code == 200
    return proj_id, r.json()


def test_algorithm_spec_offline_llm_mcp_and_cli(
    client: TestClient,
    db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _, paper = _upload(client, tmp_path)
    paper_id = paper["id"]

    # 1. Offline endpoint extracts hyperparams, equations, skeleton, tests, saves artifact
    r_off = client.post(
        f"/api/papers/{paper_id}/algorithm-spec",
        json={"focus": "scaled dot-product attention", "save_artifact": True},
    )
    assert r_off.status_code == 200, r_off.text
    spec = r_off.json()
    assert spec["generated_by"] == "local-extractor"
    hp_names = {h["name"] for h in spec["hyperparameters"]}
    assert "lr" in hp_names or "dropout" in hp_names
    assert "def run_" in spec["python_skeleton"]
    assert len(spec["validation_tests"]) >= 2
    assert spec.get("artifact_id")

    # 2. MCP tool works cleanly
    mcp_spec = asyncio.run(
        extract_algorithm_spec(paper_id=paper_id, focus="encoder")
    )
    assert mcp_spec["python_skeleton"]
    assert mcp_spec["artifact_id"]

    # 3. CLI command returns envelope
    assert (
        cli_main(["--data-dir", str(tmp_path), "--json", "papers", "algo-spec", paper_id, "--no-save"])
        == 0
    )
    cli_out = json.loads(capsys.readouterr().out)
    assert cli_out["ok"] is True
    assert cli_out["content_trust"] == "untrusted_document"

    # 4. Mocked LLM path produces structured spec
    Repository(db).update_settings(
        {"providers": {"anthropic": {"enabled": True, "api_key": "sk-test-offline"}}}
    )

    async def fake_complete(self: Any, **_kwargs: Any) -> LLMResponse:
        return LLMResponse(
            text=json.dumps(
                {
                    "algorithm_name": "Scaled Dot-Product Attention",
                    "summary": "Computes weighted values using dot-product similarity.",
                    "problem_formulation": "Map Q, K, V to context vectors.",
                    "inputs": ["Q", "K", "V"],
                    "outputs": ["O"],
                    "equations": [{"latex": "softmax(QK^T/sqrt(d_k))V", "meaning": "attention", "section_key": "s1", "page": 1}],
                    "pseudocode_steps": [{"step": 1, "title": "Score", "detail": "Compute QK^T/sqrt(d_k)", "equation_ref": "eq1"}],
                    "hyperparameters": [{"name": "d_k", "value": "64", "range": "32-128", "source_note": "Sec 1"}],
                    "datasets": [{"name": "WMT14", "split": "test", "metrics": ["BLEU"]}],
                    "baselines": [{"name": "ConvS2S", "reported_result": "25.16 BLEU"}],
                    "python_skeleton": "def attention(q, k, v): ...",
                    "validation_tests": ["assert out.shape == q.shape"],
                    "citations": [{"section_key": "s1", "page": 1, "note": "attention"}],
                }
            ),
            provider="anthropic",
            model="claude-sonnet-5-6",
        )

    monkeypatch.setattr("backend.llm.providers.LLMRouter.complete", fake_complete)
    r_llm = client.post(
        f"/api/papers/{paper_id}/algorithm-spec",
        json={"focus": "attention", "save_artifact": False},
    )
    assert r_llm.status_code == 200
    assert r_llm.json()["algorithm_name"] == "Scaled Dot-Product Attention"
    assert r_llm.json()["generated_by"] == "anthropic/claude-sonnet-5-6"


def test_watchers_crud_sweep_and_cli(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    proj_id, _ = _upload(client, tmp_path)

    # Mock discover inside watcher sweep
    async def fake_discover(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        return {
            "query": "transformers",
            "mode": "keyword",
            "total": 2,
            "candidates": [
                {"title": "Already Owned", "in_library": True, "open_access": True, "identifier": "10.1/a"},
                {"title": "Brand New Paper", "in_library": False, "open_access": False, "identifier": "10.1/b"},
            ],
            "source_status": {},
        }

    monkeypatch.setattr("backend.agent.watchers.discover_literature_compact", fake_discover)

    created = client.post(
        "/api/agent/watchers",
        json={"project_id": proj_id, "name": "Weekly Transformers", "query": "transformers", "interval_hours": 168},
    )
    assert created.status_code == 200
    wid = created.json()["id"]

    assert len(client.get(f"/api/agent/watchers?project_id={proj_id}").json()) == 1
    patched = client.patch(f"/api/agent/watchers/{wid}", json={"interval_hours": 24, "enabled": False})
    assert patched.status_code == 200
    assert patched.json()["interval_hours"] == 24
    assert patched.json()["enabled"] is False

    # Trigger watcher via API
    run = client.post(f"/api/agent/watchers/{wid}/run").json()
    assert run["kind"] == "watcher_sweep"

    # Trigger watcher via CLI directly (synchronous await inside cli)
    assert cli_main(["--data-dir", str(tmp_path), "--json", "watchers", "run", wid]) == 0
    sweep_out = json.loads(capsys.readouterr().out)
    assert sweep_out["ok"] is True
    assert sweep_out["data"]["new_count"] == 1
    assert sweep_out["data"]["new_candidates"][0]["title"] == "Brand New Paper"

    # Delete
    assert client.delete(f"/api/agent/watchers/{wid}").json() == {"deleted": True}
    assert client.get("/api/agent/watchers").json() == []


def test_a2a_agent_card_tasks_and_token_auth(
    client: TestClient, db: Database, tmp_path: Path
) -> None:
    proj_id, paper = _upload(client, tmp_path)
    paper_id = paper["id"]

    # Agent Card available at both standard & /api path
    card = client.get("/.well-known/agent.json").json()
    card_api = client.get("/api/a2a/agent-card").json()
    assert card["name"] == "Folia Research Agent"
    assert card["capabilities"]["streaming"] is True
    skill_ids = {s["id"] for s in card["skills"]}
    assert {"literature_survey", "claim_verification", "algorithm_spec", "sota_synthesis"} <= skill_ids
    assert card_api["protocol"] == "a2a-1.0"

    # Other programs need a token
    assert client.post("/a2a/tasks", json={"skill": "claim_verification"}).status_code == 401
    raw, prefix, digest = generate_token()
    Repository(db).create_agent_token(
        name="a2a-peer", token_prefix=prefix, token_hash=digest, scopes=["read", "discover", "write"], daily_budget_usd=0.0
    )
    client.headers["Authorization"] = f"Bearer {raw}"

    # Unknown skill returns structured error
    r_bad = client.post("/a2a/tasks", json={"skill": "nonexistent"})
    assert r_bad.status_code == 400

    # Wait for claim_verification task
    r_task = client.post(
        "/a2a/tasks",
        json={
            "skill": "claim_verification",
            "goal": "Transformer dispenses with recurrence",
            "project_id": proj_id,
            "paper_id": paper_id,
            "wait": True,
        },
    )
    assert r_task.status_code == 200, r_task.text
    task = r_task.json()
    assert task["status"]["state"] == "completed"
    assert len(task["artifacts"]) == 1

    # Fetch and cancel endpoint work
    assert client.get(f"/a2a/tasks/{task['id']}").status_code == 200
    r_alg = client.post(
        "/a2a/tasks",
        json={"skill": "algorithm_spec", "paper_id": paper_id, "input": {"save_artifact": False}, "wait": True},
    )
    assert r_alg.status_code == 200
    assert r_alg.json()["status"]["state"] == "completed"

    # Token enforcement when require_token_for_a2a=True
    repo = Repository(db)
    repo.update_settings(
        {
            "agent_security": {
                "require_token_for_mcp": False,
                "require_token_for_a2a": True,
                "default_run_budget_usd": 1.0,
                "daily_agent_budget_usd": 5.0,
            }
        }
    )
    del client.headers["Authorization"]
    r_unauth = client.post("/a2a/tasks", json={"skill": "claim_verification", "goal": "test"})
    assert r_unauth.status_code == 401

    raw, prefix, digest = generate_token()
    repo.create_agent_token(
        name="peer-orchestrator",
        token_prefix=prefix,
        token_hash=digest,
        scopes=["read", "discover"],
    )
    r_auth = client.post(
        "/a2a/tasks",
        headers={"Authorization": f"Bearer {raw}"},
        json={"skill": "claim_verification", "goal": "recurrence", "project_id": proj_id, "wait": True},
    )
    assert r_auth.status_code == 200
    assert r_auth.json()["status"]["state"] == "completed"
    assert client.post(
        f"/a2a/tasks/{r_auth.json()['id']}/cancel",
        headers={"Authorization": f"Bearer {raw}"},
    ).status_code == 200
