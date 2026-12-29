"""Figure extraction, visual plan and inline-visual prompts. Fully offline."""

from __future__ import annotations

import json
import re
import shutil
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from backend.db.database import Database, set_db
from backend.db.models import PaperOut, PaperSectionOut
from backend.db.repositories import Repository
from backend.ingestion.figures import CAPTION_RE, extract_paper_figures
from backend.ingestion.parser import parse_pdf
from backend.llm.generators import (
    build_rag_prompt,
    generate_figure_explanations,
    generate_section_easy_read,
    generate_visual_plan,
)
from backend.llm.providers import LLMResponse, LLMRouter
from backend.main import create_app

SAMPLES = Path(__file__).resolve().parents[2] / "SAMPLE_PAPERS"
ARXIV = "1706.03762v7.pdf"
EV = "EV_Francia_SplitTech.pdf"
HEAT = "Heat_Pump_Analysis_SplitTech.pdf"
STLF = "Hybrid_STLF_ITISE.pdf"
EXPECTED_FIGURES = {ARXIV: 5, EV: 3, HEAT: 7, STLF: 7}
NON_VISUAL = re.compile(r"abstract|related work|reference|acknowledg|conclu|appendix", re.I)
FENCES = ("folia-flow", "folia-chart", "folia-anim")


def _sample(name: str) -> Path:
    path = SAMPLES / name
    if not path.is_file():
        pytest.skip(f"sample paper {name} is not available")
    return path


@pytest.fixture()
def db(tmp_path: Path) -> Database:
    database = Database(tmp_path / "test_folia.db", embedding_dim=384)
    set_db(database)
    return database


@pytest.fixture()
def client(db: Database) -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _upload(client: TestClient, name: str) -> str:
    project_id = client.get("/api/projects").json()[0]["id"]
    with _sample(name).open("rb") as handle:
        response = client.post(
            f"/api/projects/{project_id}/papers/upload",
            files={"file": (name, handle, "application/pdf")},
            data={"resolve_remote": "false"},
        )
    assert response.status_code == 200, response.text
    return response.json()["id"]


class FakeRouter:
    """Stands in for LLMRouter: records prompts and replies with a fixed payload."""

    def __init__(self, reply: dict[str, Any] | None = None, *, available: bool = True) -> None:
        self.reply = reply
        self.available = available
        self.calls: list[dict[str, Any]] = []

    def has_provider(self, profile: str = "balanced") -> bool:
        return self.available

    async def complete(self, **kwargs: Any) -> LLMResponse | None:
        self.calls.append(kwargs)
        if self.reply is None:
            return None
        return LLMResponse(text=json.dumps(self.reply), provider="fake", model="m")


def _paper() -> PaperOut:
    return PaperOut(id="p1", project_id="x", title="Test Paper", file_path="none.pdf")


def _section(key: str, title: str, content: str, order: int = 0) -> PaperSectionOut:
    return PaperSectionOut(
        id=key,
        paper_id="p1",
        section_key=key,
        title=title,
        level=1,
        page_start=order + 1,
        page_end=order + 1,
        content=content,
        order_index=order,
    )


def _sections() -> list[PaperSectionOut]:
    filler = " The design is described in detail here." * 10
    return [
        _section("s1", "Abstract", "We propose a system." + filler, 0),
        _section("s2", "2 Related Work", "Earlier systems." + filler, 1),
        _section("s3", "3 System Architecture", "An encoder feeds a decoder." + filler, 2),
        _section("s4", "4 Thresholding Algorithm", "Step 1 detects peaks." + filler, 3),
        _section("s5", "5 Results", "Accuracy 91.2% vs 84.5% and 80.1%." + filler, 4),
        _section("s6", "6 Conclusion", "It works well." + filler, 5),
        _section("s7", "References", "[1] A. Author." + filler, 6),
    ]


# ---------- Extraction ----------
def test_caption_regex_requires_delimiter() -> None:
    assert CAPTION_RE.match("Fig. 3. Visualization of intervals.")
    assert CAPTION_RE.match("Figure 2: (left) Attention.")
    assert not CAPTION_RE.match("Fig. 3 illustrates the interpretative challenges")
    assert not CAPTION_RE.match("Figure 1 compares the high-frequency fluctuations")


@pytest.mark.parametrize("name", list(EXPECTED_FIGURES))
def test_extracts_figures_from_sample_papers(name: str, tmp_path: Path) -> None:
    pdf = _sample(name)
    sections = parse_pdf(pdf).sections
    output = tmp_path / "figs"
    figures = extract_paper_figures(pdf, output, sections)

    numbers = [f["figure_number"] for f in figures]
    assert numbers == [str(n) for n in range(1, EXPECTED_FIGURES[name] + 1)]
    keys = {s["section_key"] for s in sections}
    for figure in figures:
        assert set(figure) == {
            "id",
            "figure_number",
            "label",
            "caption",
            "page_number",
            "section_key",
            "image_filename",
            "width",
            "height",
        }
        assert figure["section_key"] in keys
        assert 0 < figure["width"] <= 1601 and figure["height"] > 0
        assert (output / figure["image_filename"]).read_bytes().startswith(b"\x89PNG")
    captions = " ".join(f["caption"] for f in figures)
    assert "illustrates the interpretative challenges" not in captions
    assert "compares the high-frequency fluctuations" not in captions

    by_number = {f["figure_number"]: f for f in figures}
    if name == ARXIV:
        assert by_number["1"]["page_number"] == 3 and by_number["2"]["page_number"] == 4
    if name == EV:
        assert [f["page_number"] for f in figures] == [3, 5, 6]
    if name == HEAT:
        # Vector plots; Figures 2-7 sit in single columns.
        assert by_number["1"]["page_number"] == 3
        assert all(by_number[n]["width"] < 800 for n in "234567")
    if name == STLF:
        assert min(f["page_number"] for f in figures) >= 3  # journal logos on p.1 ignored
        # Captions wrapped over several text blocks are complete.
        assert by_number["4"]["caption"].endswith("representative centroid.")


# ---------- Figure routes ----------
def test_figure_endpoints(client: TestClient, db: Database) -> None:
    paper_id = _upload(client, EV)
    response = client.get(f"/api/papers/{paper_id}/figures")
    assert response.status_code == 200
    figures = response.json()["figures"]
    assert [f["figure_number"] for f in figures] == ["1", "2", "3"]
    assert all(f["explanation"] for f in figures)

    image = client.get(figures[0]["image_url"])
    assert image.status_code == 200 and image.headers["content-type"] == "image/png"

    repo = Repository(db)
    assert repo.find_cached_block(paper_id, "paper_figures", "raw", section_id="__meta__")
    # The offline fallback must not be cached.
    assert not repo.find_cached_block(paper_id, "figure_explanations", "en", section_id="__meta__")

    fig_dir = db.db_path.parent / "papers" / f"{paper_id}_figures"
    (fig_dir / "stale.png").write_bytes(b"x")
    assert client.get(f"/api/papers/{paper_id}/figures?force=true").status_code == 200
    assert not (fig_dir / "stale.png").exists()

    # A deleted image directory is rebuilt rather than served from the cached list.
    shutil.rmtree(fig_dir)
    client.get(f"/api/papers/{paper_id}/figures")
    assert client.get(figures[0]["image_url"]).status_code == 200

    assert client.delete(f"/api/papers/{paper_id}").status_code == 200
    assert not fig_dir.exists()
    assert client.get(f"/api/papers/{paper_id}/figures").status_code == 404


def test_figure_filename_validation(client: TestClient, db: Database) -> None:
    paper_id = _upload(client, EV)
    (db.db_path.parent / "papers" / "secret.png").write_bytes(b"secret")
    base = f"/api/papers/{paper_id}/figures"
    for name in ("..%2Fsecret.png", "%2E%2E%2Fsecret.png", "..secret.png", "..%5Csecret.png", "a.txt"):
        response = client.get(f"{base}/{name}")
        assert response.status_code in (400, 404), name
        assert response.content != b"secret"
    assert client.get(f"{base}/..secret.png").status_code == 400
    assert client.get(f"{base}/missing.png").status_code == 404


def test_missing_pdf_returns_no_figures(client: TestClient, db: Database) -> None:
    paper_id = _upload(client, EV)
    paper = Repository(db).get_paper(paper_id)
    assert paper is not None
    Path(paper.file_path).unlink()
    assert client.get(f"/api/papers/{paper_id}/figures").json() == {"figures": []}


async def test_figure_explanations_batch_one_call() -> None:
    figures = [
        {"id": "fig-1-p1", "figure_number": "1", "label": "Figure 1", "caption": "A.", "section_key": "s3"},
        {"id": "fig-2-p1", "figure_number": "2", "label": "Figure 2", "caption": "B.", "section_key": "s5"},
    ]
    router = FakeRouter({"fig-1-p1": "Look here. Then there.", "bogus": "x"})
    mapping, from_llm = await generate_figure_explanations(
        router, paper=_paper(), figures=figures, sections=_sections()
    )
    assert from_llm and len(router.calls) == 1 and router.calls[0]["profile"] == "fast"
    assert mapping["fig-1-p1"] == "Look here. Then there."
    assert set(mapping) == {"fig-1-p1", "fig-2-p1"}

    mapping, from_llm = await generate_figure_explanations(
        FakeRouter(available=False), paper=_paper(), figures=figures, sections=_sections()
    )
    assert not from_llm and all(mapping.values())


# ---------- Visual plan ----------
async def test_heuristic_visual_plan_excludes_back_matter() -> None:
    plan = await generate_visual_plan(
        FakeRouter(available=False), paper=_paper(), sections=_sections(), chunks=[]
    )
    assert plan["generated_by"] == "local-extractor"
    assert {s["kind"]: s["section_key"] for s in plan["slots"]} == {
        "architecture": "s3",
        "table_chart": "s5",
        "algorithm": "s4",
    }
    assert all(set(s) == {"slot_id", "section_key", "kind", "label", "topic"} for s in plan["slots"])


async def test_visual_plan_without_numbers_has_no_chart() -> None:
    sections = [s for s in _sections() if s.section_key != "s5"]
    plan = await generate_visual_plan(
        FakeRouter(available=False), paper=_paper(), sections=sections, chunks=[]
    )
    assert "table_chart" not in {s["kind"] for s in plan["slots"]}


async def test_llm_visual_plan_is_validated() -> None:
    reply = {
        "slots": [
            {"section_key": "s1", "kind": "architecture", "label": "In abstract"},
            {"section_key": "nope", "kind": "architecture", "label": "Unknown"},
            {"section_key": "s3", "kind": "architecture", "label": "Encoder"},
            {"section_key": "s4", "kind": "micro_sim", "label": "Thresholds", "topic": "Threshold"},
            {"section_key": "s5", "kind": "algorithm", "label": "Second mechanism"},
            {"section_key": "s5", "kind": "table_chart", "label": "Accuracy"},
        ]
    }
    plan = await generate_visual_plan(
        FakeRouter(reply), paper=_paper(), sections=_sections(), chunks=[]
    )
    assert plan["generated_by"] == "fake:m"
    assert [(s["kind"], s["section_key"]) for s in plan["slots"]] == [
        ("architecture", "s3"),
        ("micro_sim", "s4"),
        ("table_chart", "s5"),
    ]

    broken = await generate_visual_plan(
        FakeRouter({"slots": "nonsense"}), paper=_paper(), sections=_sections(), chunks=[]
    )
    assert broken["generated_by"] == "local-extractor" and len(broken["slots"]) == 3


@pytest.mark.parametrize("name", list(EXPECTED_FIGURES))
def test_visual_plan_route_on_samples(name: str, client: TestClient) -> None:
    paper_id = _upload(client, name)
    plan = client.post(f"/api/papers/{paper_id}/visual-plan", json={}).json()
    assert plan["generated_by"] == "local-extractor"
    assert 2 <= len(plan["slots"]) <= 3
    kinds = [s["kind"] for s in plan["slots"]]
    assert len(set(kinds)) == len(kinds)
    titles = {s["section_key"]: s["title"] for s in client.get(f"/api/papers/{paper_id}/sections").json()}
    for slot in plan["slots"]:
        assert not NON_VISUAL.search(titles[slot["section_key"]])
        assert slot["cached"] is False and slot["data"] is None


def test_visual_plan_hydrates_studio_cache(client: TestClient, db: Database) -> None:
    paper_id = _upload(client, ARXIV)
    repo = Repository(db)
    plan = client.post(f"/api/papers/{paper_id}/visual-plan").json()
    assert not repo.find_cached_block(paper_id, "visual_plan", "en", section_id="__meta__")

    block_types = {
        "architecture": "diagram_reactflow",
        "algorithm": "algorithm_trace",
        "table_chart": "table_chart",
        "micro_sim": "micro_sim",
    }
    for slot in plan["slots"]:
        repo.upsert_cached_block(
            paper_id,
            block_types[slot["kind"]],
            "en",
            {"generated_by": "fake:m", "title": slot["kind"]},
            section_id="__viz__",
        )
    hydrated = client.post(f"/api/papers/{paper_id}/visual-plan").json()
    assert all(s["cached"] and s["data"]["title"] == s["kind"] for s in hydrated["slots"])
    assert client.post("/api/papers/nope/visual-plan").status_code == 404


def test_local_viz_fallback_does_not_stick(client: TestClient, db: Database) -> None:
    paper_id = _upload(client, EV)
    for path, block_type in (
        ("architecture-flow", "diagram_reactflow"),
        ("algorithm-trace", "algorithm_trace"),
    ):
        response = client.post(f"/api/papers/{paper_id}/visualizations/{path}")
        assert response.json()["generated_by"] == "local-extractor"
        assert not Repository(db).find_cached_block(paper_id, block_type, "en", section_id="__viz__")


def test_llm_visual_plan_and_explanations_are_cached(
    client: TestClient, db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    paper_id = _upload(client, EV)
    repo = Repository(db)
    keys = [s.section_key for s in repo.list_sections(paper_id) if not NON_VISUAL.search(s.title)]
    calls: list[str] = []

    async def complete(self: LLMRouter, **kwargs: Any) -> LLMResponse:
        calls.append(kwargs["prompt"])
        if "figure id" in kwargs["prompt"]:
            ids = re.findall(r"^id=(\S+)", kwargs["prompt"], re.M)
            reply: dict[str, Any] = {i: "Watch this. Then that." for i in ids}
        else:
            reply = {
                "slots": [
                    {"section_key": keys[0], "kind": "architecture", "label": "A"},
                    {"section_key": keys[1], "kind": "micro_sim", "label": "B"},
                ]
            }
        return LLMResponse(text=json.dumps(reply), provider="fake", model="m")

    monkeypatch.setattr(LLMRouter, "complete", complete)
    monkeypatch.setattr(LLMRouter, "has_provider", lambda self, profile="balanced": True)
    for _ in range(2):
        figures = client.get(f"/api/papers/{paper_id}/figures").json()["figures"]
        assert figures[0]["explanation"] == "Watch this. Then that."
        assert client.post(f"/api/papers/{paper_id}/visual-plan").json()["generated_by"] == "fake:m"
    assert len(calls) == 2


# ---------- Prompts ----------
async def test_easy_read_inline_visual_instructions() -> None:
    router = FakeRouter()
    await generate_section_easy_read(router, paper=_paper(), section=_sections()[2])
    prompt = router.calls[0]["prompt"]
    assert all(fence in prompt for fence in FENCES)
    assert "at most ONE" in prompt and "x_key" in prompt and "tensor_shape" in prompt

    for title in ("Abstract", "I. INTRODUCTION", "2 Related Work", "7 Conclusion"):
        router = FakeRouter()
        await generate_section_easy_read(router, paper=_paper(), section=_section("s", title, "Text."))
        assert "Do NOT include any folia-flow" in router.calls[0]["prompt"]
        assert "x_key" not in router.calls[0]["prompt"]


def test_rag_prompt_offers_visual_fences() -> None:
    prompt = build_rag_prompt(question="Show the pipeline", hits=[], scope="full_paper").prompt
    assert all(fence in prompt for fence in FENCES)
    assert "only evidence from the retrieved passages" in prompt
