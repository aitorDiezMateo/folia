"""Studio 2.0 artifact library, refinement, pinning and multi-paper artifacts. Fully offline."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.db.database import Database, set_db
from backend.db.models import PaperOut, ProjectCreate
from backend.db.repositories import Repository
from backend.llm.generators import (
    STUDIO_KINDS,
    generate_custom_lab,
    generate_multi_paper_artifact,
    refine_studio_artifact,
)
from backend.llm.providers import LLMResponse, LLMRouter
from backend.main import create_app

LAB = {
    "title": "Model lab",
    "description": "A lab. With sliders.",
    "html_code": "<!DOCTYPE html><html><head></head><body><input type=range></body></html>",
    "suggested_refinements": ["Add a plot"],
}


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "test_folia.db", embedding_dim=384)
    set_db(database)
    return database


@pytest.fixture()
def client(db: Database) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


@pytest.fixture()
def repo(db: Database) -> Repository:
    return Repository(db)


def _make_paper(repo: Repository, project_id: str, title: str = "Sparse Attention") -> PaperOut:
    paper = repo.create_paper(
        project_id=project_id,
        title=title,
        authors=["A. Author"],
        year=2024,
        doi="",
        arxiv_id="",
        venue="NeurIPS",
        abstract="We propose sparse attention that reaches 91.2% accuracy.",
        csl_json={},
        file_path="missing.pdf",
        short_summary="Sparse attention.",
        page_count=6,
        parsed_markdown="",
    )
    repo.replace_sections(
        paper.id,
        [
            {"section_key": "sec-1", "title": "3 Method", "content": "TOPK_MARKER selects keys."},
            {"section_key": "sec-2", "title": "4 Results", "content": "Accuracy 91.2% vs 84.5%."},
        ],
    )
    return paper


@pytest.fixture()
def project_id(client: TestClient) -> str:
    return client.get("/api/projects").json()[0]["id"]


@pytest.fixture()
def paper(client: TestClient, repo: Repository, project_id: str) -> PaperOut:
    return _make_paper(repo, project_id)


@pytest.fixture()
def llm(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """A fake provider. Records every call and answers with a lab."""
    calls: list[dict[str, Any]] = []

    async def complete(self: LLMRouter, **kwargs: Any) -> LLMResponse:
        calls.append(kwargs)
        return LLMResponse(text=json.dumps(LAB), provider="fake", model="m")

    monkeypatch.setattr(LLMRouter, "complete", complete)
    monkeypatch.setattr(LLMRouter, "has_provider", lambda self, profile="balanced": True)
    return calls


def _create(client: TestClient, paper_id: str, **body: Any) -> dict[str, Any]:
    response = client.post(f"/api/papers/{paper_id}/studio/artifacts", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_table_is_added_to_an_existing_database(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    first = Database(path)
    with first.connection() as conn:
        conn.execute("DROP TABLE studio_artifacts")
    with Database(path).connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM studio_artifacts").fetchone()[0] == 0


def test_repository_crud_and_cascade(repo: Repository) -> None:
    project = repo.create_project(ProjectCreate(name="P"))
    paper = _make_paper(repo, project.id)
    single = repo.create_artifact(
        paper_id=paper.id, project_id=project.id, kind="custom_lab", title="One", data={"a": 1}
    )
    multi = repo.create_artifact(
        project_id=project.id, group_id="g1", kind="table_chart", title="Many", data={"a": 1}
    )
    assert [a.id for a in repo.list_paper_artifacts(paper.id)] == [single.id]
    assert [a.id for a in repo.list_project_artifacts(project.id)] == [multi.id]
    assert [a.id for a in repo.list_project_artifacts(project.id, "g1")] == [multi.id]
    assert repo.list_project_artifacts(project.id, "other") == []

    updated = repo.append_artifact_version(single.id, "more", {"a": 2})
    assert updated and updated.current_version == 2 and updated.current_data() == {"a": 2}
    assert updated.versions[0].data == {"a": 1}
    assert repo.append_artifact_version("nope", "x", {}) is None

    repo.delete_paper(paper.id)
    assert repo.get_artifact(single.id) is None
    repo.delete_project(project.id)
    assert repo.get_artifact(multi.id) is None


@pytest.mark.parametrize("kind", STUDIO_KINDS)
def test_every_kind_works_offline(client: TestClient, paper: PaperOut, kind: str) -> None:
    artifact = _create(client, paper.id, kind=kind, prompt="Focus on <b>keys</b>")
    data = artifact["versions"][0]["data"]
    assert artifact["current_version"] == 1 and artifact["title"]
    assert data["generated_by"] == "local-extractor"
    assert data["suggested_refinements"]
    if kind in ("custom_lab", "micro_sim"):
        assert data["html_code"].lower().startswith("<!doctype html")
        assert "Content-Security-Policy" in data["html_code"]
        assert "<b>keys</b>" not in data["html_code"].replace(data["title"], "")
        assert "src=\"http" not in data["html_code"]


def test_refine_rollback_and_delete(client: TestClient, paper: PaperOut) -> None:
    artifact = _create(client, paper.id)
    base = f"/api/studio/artifacts/{artifact['id']}"
    original = artifact["versions"][0]["data"]

    refined = client.post(f"{base}/refine", json={"instruction": "Add a plot"}).json()
    assert refined["current_version"] == 2 and len(refined["versions"]) == 2
    assert refined["versions"][0]["data"] == original
    assert refined["versions"][1]["data"]["note"]  # offline: unchanged, and says so
    assert refined["versions"][1]["data"]["html_code"] == original["html_code"]

    rolled = client.patch(base, json={"current_version": 1, "title": "Renamed"}).json()
    assert rolled["current_version"] == 1 and rolled["title"] == "Renamed"
    again = client.post(f"{base}/refine", json={"instruction": "Again"}).json()
    assert again["current_version"] == 3 and len(again["versions"]) == 3

    listed = client.get(f"/api/papers/{paper.id}/studio/artifacts").json()
    assert [a["id"] for a in listed] == [artifact["id"]]
    assert client.delete(base).json() == {"deleted": True}
    assert client.delete(base).status_code == 404


def test_initial_data_with_and_without_refinement(
    client: TestClient, paper: PaperOut, llm: list[dict[str, Any]]
) -> None:
    preset = {"title": "Preset", "html_code": "<html><body>old</body></html>"}
    plain = _create(client, paper.id, initial_data=preset)
    assert plain["current_version"] == 1 and plain["versions"][0]["data"] == preset
    assert llm == []

    both = _create(client, paper.id, initial_data=preset, refine_instruction="Add sliders")
    assert both["current_version"] == 2
    assert both["versions"][0]["data"] == preset
    assert "range" in both["versions"][1]["data"]["html_code"]
    assert both["versions"][1]["instruction"] == "Add sliders"
    assert "<body>old</body>" in llm[0]["prompt"] and llm[0]["long_output"]


def test_scoped_creation_reaches_the_prompt(
    client: TestClient,
    db: Database,
    repo: Repository,
    paper: PaperOut,
    llm: list[dict[str, Any]],
) -> None:
    artifact = _create(client, paper.id, scope_type="section", scope_ref="sec-1", prompt="Zoom")
    assert artifact["scope_ref"] == "sec-1" and artifact["title"] == "Model lab"
    assert "FOCUS (3 Method)" in llm[-1]["prompt"] and "TOPK_MARKER" in llm[-1]["prompt"]
    assert llm[-1]["profile"] == "frontier"

    fig_dir = db.db_path.parent / "papers" / f"{paper.id}_figures"
    fig_dir.mkdir(parents=True)
    (fig_dir / "f.png").write_bytes(b"png")
    figure = {
        "id": "fig-1-p3",
        "label": "Figure 1",
        "caption": "CAPTION_MARKER",
        "page_number": 3,
        "section_key": "sec-1",
        "image_filename": "f.png",
    }
    repo.upsert_cached_block(paper.id, "paper_figures", "raw", {"figures": [figure]}, "__meta__")
    _create(client, paper.id, scope_type="figure", scope_ref="fig-1-p3")
    assert "CAPTION_MARKER" in llm[-1]["prompt"] and "TOPK_MARKER" in llm[-1]["prompt"]

    _create(
        client,
        paper.id,
        scope_type="crop",
        scope_ref="page 4",
        crop_text="CROP_MARKER",
        crop_image_base64="aGVsbG8=",
    )
    assert "CROP_MARKER" in llm[-1]["prompt"] and llm[-1]["image_base64"] == "aGVsbG8="


def test_focused_standard_kind_keeps_its_schema(
    client: TestClient, paper: PaperOut, monkeypatch: pytest.MonkeyPatch
) -> None:
    prompts: list[str] = []
    reply = {"nodes": [{"id": "n1"}], "edges": [], "steps": [{"step_number": 1}]}

    async def complete(self: LLMRouter, **kwargs: Any) -> LLMResponse:
        prompts.append(kwargs["prompt"])
        return LLMResponse(text=json.dumps(reply), provider="fake", model="m")

    monkeypatch.setattr(LLMRouter, "complete", complete)
    artifact = _create(client, paper.id, kind="architecture", prompt="Only the SELECTOR module")
    data = artifact["versions"][0]["data"]
    assert data["nodes"] == reply["nodes"] and data["suggested_refinements"]
    assert "Only the SELECTOR module" in prompts[0]


async def test_invalid_refinement_keeps_the_artifact() -> None:
    class BadRouter:
        def has_provider(self, profile: str = "balanced") -> bool:
            return True

        async def complete(self, **kwargs: Any) -> LLMResponse:
            return LLMResponse(text='{"nodes": []}', provider="fake", model="m")

    current = {"nodes": [{"id": "n1"}], "edges": [], "steps": [{"step_number": 1}]}
    data = await refine_studio_artifact(
        BadRouter(), kind="architecture", current_data=current, instruction="x", context_text=""
    )
    assert data["nodes"] == current["nodes"] and data["note"]

    huge = {"html_code": "<html>" + "x" * 50000 + "</html>"}
    data = await refine_studio_artifact(
        BadRouter(), kind="custom_lab", current_data=huge, instruction="x", context_text=""
    )
    assert data["html_code"] == huge["html_code"] and data["note"]


async def test_lab_accepts_a_fenced_document(paper: PaperOut) -> None:
    class FencedRouter:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            text = "Here:\n```html\n<!DOCTYPE html><html><body>hi</body></html>\n```"
            return LLMResponse(text=text, provider="fake", model="m")

    data = await generate_custom_lab(FencedRouter(), paper=paper, sections=[], prompt="p")
    assert data["generated_by"] == "fake:m" and "<body>hi</body>" in data["html_code"]


def test_pin_and_repin(client: TestClient, paper: PaperOut) -> None:
    artifact = _create(client, paper.id)
    base = f"/api/studio/artifacts/{artifact['id']}"

    first = client.post(f"{base}/pin", json={"section_id": "sec-1"}).json()
    block = first["block"]
    assert block["block_type"] == "studio_artifact" and block["section_id"] == "sec-1"
    assert block["content"]["version"] == 1
    assert first["artifact"]["pinned_block_id"] == block["id"]

    client.post(f"{base}/refine", json={"instruction": "more"})
    second = client.post(f"{base}/pin", json={"section_id": "sec-2"}).json()["block"]
    assert second["id"] == block["id"] and second["content"]["version"] == 2

    # A pin stays visible whatever language the paper is being read in.
    for query in ("", "?language=es"):
        blocks = client.get(f"/api/papers/{paper.id}/blocks{query}").json()
        assert [b["id"] for b in blocks if b["block_type"] == "studio_artifact"] == [block["id"]]

    client.delete(f"/api/blocks/{block['id']}")
    assert client.get(f"/api/papers/{paper.id}/studio/artifacts").json()[0]["pinned_block_id"] == ""
    assert client.post(f"{base}/pin", json={}).json()["block"]["id"] != block["id"]


@pytest.mark.parametrize("kind", ["custom_lab", "table_chart", "architecture"])
def test_multi_paper_create_and_refine(
    client: TestClient, repo: Repository, project_id: str, paper: PaperOut, kind: str
) -> None:
    _make_paper(repo, project_id, "</script><script>alert(1)</script>")
    url = f"/api/projects/{project_id}/studio/artifacts"
    response = client.post(url, json={"kind": kind})
    assert response.status_code == 200, response.text
    artifact = response.json()
    assert artifact["paper_id"] is None and artifact["project_id"] == project_id
    data = artifact["versions"][0]["data"]
    if kind == "table_chart":
        assert data["x_key"] == "paper" and len(data["data"]) == 2
    elif kind == "architecture":
        assert len(data["steps"]) == 2 and data["edges"]
    else:
        assert "<script>alert(1)" not in data["html_code"]

    refined = client.post(
        f"/api/studio/artifacts/{artifact['id']}/refine", json={"instruction": "Sort by year"}
    ).json()
    assert refined["current_version"] == 2
    assert [a["id"] for a in client.get(url).json()] == [artifact["id"]]
    assert client.get(f"/api/papers/{paper.id}/studio/artifacts").json() == []
    assert client.post(f"/api/studio/artifacts/{artifact['id']}/pin", json={}).status_code == 400


def test_multi_paper_group_filter(
    client: TestClient, repo: Repository, project_id: str, paper: PaperOut
) -> None:
    group = client.post(f"/api/projects/{project_id}/groups", json={"name": "Attention"}).json()
    url = f"/api/projects/{project_id}/studio/artifacts"
    body = {"kind": "table_chart", "group_id": group["id"]}
    assert client.post(url, json=body).status_code == 400  # empty group
    repo.assign_paper_groups(paper.id, [group["id"]])
    artifact = client.post(url, json=body).json()
    assert artifact["group_id"] == group["id"]
    assert len(client.get(f"{url}?group_id={group['id']}").json()) == 1
    assert client.get(f"{url}?group_id=other").json() == []
    assert client.post(url, json={"group_id": "nope"}).status_code == 404


async def test_multi_paper_prompt_holds_every_paper(paper: PaperOut) -> None:
    prompts: list[str] = []

    class Router:
        async def complete(self, **kwargs: Any) -> LLMResponse:
            prompts.append(kwargs["prompt"])
            reply = {"data": [{"paper": "a", "s": 1}], "series": [{"key": "s"}]}
            return LLMResponse(text=json.dumps(reply), provider="fake", model="m")

    data = await generate_multi_paper_artifact(
        Router(),
        project_name="P",
        papers=[paper] * 10,
        paper_digests=["DIGEST " + "y" * 90000] * 10,
        kind="table_chart",
        prompt="compare",
    )
    assert data["x_key"] == "paper" and data["generated_by"] == "fake:m"
    assert prompts[0].count("=== PAPER") == 8 and len(prompts[0]) < 52000


def test_error_cases(client: TestClient, paper: PaperOut) -> None:
    artifact = _create(client, paper.id)
    base = f"/api/studio/artifacts/{artifact['id']}"
    assert client.post(f"{base}/refine", json={"instruction": "   "}).status_code == 400
    for number in (0, 2):
        assert client.patch(base, json={"current_version": number}).status_code == 400
    assert client.patch(base, json={"title": "  "}).status_code == 400

    papers = f"/api/papers/{paper.id}/studio/artifacts"
    assert client.post(papers, json={"kind": "nope"}).status_code == 422
    assert client.post(papers, json={"scope_type": "crop"}).status_code == 400
    assert client.post(papers, json={"initial_data": {}}).status_code == 400
    for scope in ("section", "figure"):
        body = {"scope_type": scope, "scope_ref": "nope"}
        assert client.post(papers, json=body).status_code == 404

    assert client.get("/api/papers/nope/studio/artifacts").status_code == 404
    assert client.post("/api/papers/nope/studio/artifacts", json={}).status_code == 404
    assert client.get("/api/projects/nope/studio/artifacts").status_code == 404
    assert client.post("/api/projects/nope/studio/artifacts", json={}).status_code == 404
    assert client.post("/api/studio/artifacts/nope/refine", json={"instruction": "x"}).status_code == 404
    assert client.patch("/api/studio/artifacts/nope", json={}).status_code == 404
    assert client.post("/api/studio/artifacts/nope/pin", json={}).status_code == 404
