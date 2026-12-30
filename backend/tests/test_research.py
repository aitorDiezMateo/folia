"""References, alerts, quotes, tables and the ranking of outside sources. No network."""

from __future__ import annotations

import asyncio
import json
import unicodedata
from pathlib import Path
from typing import Any

import httpx
import pytest

from backend.db.database import Database
from backend.db.models import HighlightCreate
from backend.db.repositories import Repository
from backend.discover import clients
from backend.discover.merger import merge_candidates
from backend.rag.engine import HybridRAGEngine
from backend.research import alerts, evidence, extraction, references
from backend.research.identity import shares_author, title_similarity, work_key
from backend.tests.test_retrieval import FakeEmbedder, _paper

_Client = httpx.AsyncClient


@pytest.fixture()
def repo(tmp_path: Path) -> Repository:
    return Repository(Database(tmp_path / "folia.db"))


def _web(monkeypatch: pytest.MonkeyPatch, answer: Any) -> list[httpx.Request]:
    """Every request goes to ``answer`` instead of the network."""
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return answer(request)

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: _Client(transport=httpx.MockTransport(handler), **kw))

    async def instantly(_seconds: float) -> None:
        return None

    monkeypatch.setattr("asyncio.sleep", instantly)
    return seen


# ---------- References ----------
def test_reading_bibtex() -> None:
    first, second = references.parse_bibtex(
        r"""@string{x = "y"}
        @article{garcia2020, title = {{Deep} {N}ets for {\'E}nergy \& Heat}, author = "Garc{\'\i}a, Jos{\'e} and Li, Wei",
          year = 2020, doi = {https://doi.org/10.1000/ABC}, }
        @misc{b, title={Second}, eprint={2101.00001v2}, date={2021-03}}"""
    )
    assert unicodedata.normalize("NFC", first["title"]) == "Deep Nets for \u00c9nergy & Heat"
    assert first["label"] == "garcia2020" and first["year"] == 2020 and len(first["authors"]) == 2
    assert first["doi"].lower() == "10.1000/abc"
    assert second["arxiv_id"] == "2101.00001" and second["year"] == 2021


def test_reading_loose_references() -> None:
    assert references.parse_reference("2101.00001v3")["arxiv_id"] == "2101.00001"
    assert references.parse_reference("https://doi.org/10.1000/abc")["raw"] == ""
    full = references.parse_reference("Li, W. (2020). Deep nets for energy. J. Heat 4, 1999-2010. doi:10.1000/abc.")
    assert full["doi"] == "10.1000/abc" and full["raw"]


def test_finding_the_title_in_a_reference() -> None:
    for raw, title in (
        ("Vaswani, A. et al.: Attention is all you need. In: Advances in Neural Information Processing", "Attention is all you need"),
        ('K. He, X. Zhang, and J. Sun, "Deep residual learning for image recognition," in CVPR, 2016', "Deep residual learning for image recognition"),
        ("Tversky, A., & Kahneman, D. (1974). Judgment under uncertainty: Heuristics. Science", "Judgment under uncertainty"),
        ("Jumper, J. et al. Highly accurate protein structure prediction with AlphaFold. Nature 596", "Highly accurate protein structure prediction with AlphaFold"),
    ):
        assert references.title_guess(raw) == title


def test_comparing_works() -> None:
    assert title_similarity("Attention Is All You Need", "Attention is all you need.") == 1.0
    assert title_similarity("Deep nets for energy use", "Deep nets for energy use: a survey") >= 0.9
    assert title_similarity("Deep nets for energy use", "Shallow ponds and their fish") < 0.5
    assert shares_author(["García, José"], ["Jose Garcia", "Wei Li"]) and not shares_author(["Li, W."], ["Ana Paz"])
    assert work_key({"doi": "10.48550/arXiv.2101.00001"}) == work_key({"arxiv_id": "2101.00001v4"})


REAL = {
    "title": ["Occupancy Forecasts for Heating"], "DOI": "10.1000/real",
    "author": [{"given": "Rose", "family": "Quill"}], "issued": {"date-parts": [[2019]]},
}


def _registry(request: httpx.Request) -> httpx.Response:
    host, path = request.url.host, request.url.path
    if host == "api.crossref.org" and path == "/works/10.1000/real":
        return httpx.Response(200, json={"message": REAL})
    if host == "api.crossref.org" and path == "/works/10.1000/retracted":
        notice = {"type": "retraction", "DOI": "10.1000/notice", "updated": {"date-parts": [[2023, 5, 1]]}}
        return httpx.Response(200, json={"message": {**REAL, "DOI": "10.1000/retracted", "updated-by": [notice]}})
    if host == "api.crossref.org" and path == "/works":
        assert "eat" in request.url.params["query.bibliographic"] or "Office" in request.url.params["query.bibliographic"]
        return httpx.Response(200, json={"message": {"items": [REAL]}})
    if host == "api.crossref.org" and path == "/works/10.1000/busy":
        return httpx.Response(503)
    if host == "api.openalex.org":
        return httpx.Response(200, json={"results": []})
    if host == "export.arxiv.org":
        return httpx.Response(200, text='<feed xmlns="http://www.w3.org/2005/Atom"></feed>')
    return httpx.Response(404, json={})


@pytest.mark.asyncio
async def test_checking_references(repo: Repository, monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _web(monkeypatch, _registry)
    out = await references.check_references(
        repo,
        bibtex="""@a{good, title={Occupancy Forecasts for Heating}, author={Quill, Rose}, year={2019}, doi={10.1000/real}}
        @a{swapped, title={A Theory of Everything Else}, author={Quill, Rose}, year={2019}, doi={10.1000/real}}
        @a{nodoi, title={Occupancy forecasts for heating}, author={Quill, R.}, year={2011}}
        @a{invented, title={Quantum Gravity in Office Kitchens}, author={Nobody, A.}, year={2020}, doi={10.1000/none}}""",
        references=["10.1000/retracted", "10.1000/none", "10.1000/busy",
                    "Quill R. Occupancy forecasts for heating. J Heat. 2019;4:1-9."],
    )
    status = {r["reference"]: r for r in out["results"]}
    assert status["good"]["status"] == "verified"
    assert [d["field"] for d in status["swapped"]["differences"]] == ["title"]
    assert [d["field"] for d in status["nodoi"]["differences"]] == ["year"]
    assert status["invented"]["status"] == "not_found"
    assert status["10.1000/retracted"]["retraction"][0]["date"] == "2023-05-01"
    assert status["10.1000/none"]["status"] == "not_found"
    # A service that does not answer proves nothing about the reference.
    assert status["10.1000/busy"]["status"] == "uncertain" and "503" in status["10.1000/busy"]["detail"]
    assert out["results"][-1]["status"] == "verified"
    assert out["summary"]["retracted"] == 1

    before = len(seen)
    await references.check_references(repo, references=["10.1000/retracted"])
    assert len(seen) == before  # remembered


@pytest.mark.asyncio
async def test_a_long_list_is_split_when_time_runs_out(repo: Repository, monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow(_look: Any, ref: dict[str, Any]) -> dict[str, Any]:
        await asyncio.sleep(0.01 if ref["doi"] == "10.1000/first" else 30)
        return {"reference": ref["label"], "status": "verified"}

    monkeypatch.setattr(references, "_check_one", slow)
    monkeypatch.setattr(references, "_TIME_LIMIT", 0.1)
    out = await references.check_references(repo, references=["10.1000/first", "10.1000/second"])
    assert out["checked"] == 1 and out["next_offset"] == 1 and out["total"] == 2


# ---------- Alerts ----------
FIRST = "arXiv:2101.00001v1 [cs.LG]\nThe model has 14 states. Energy use fell by 21.4% in the winter trial."


def _atom(version: int, comment: str = "") -> str:
    return f"<feed><entry><id>http://arxiv.org/abs/2101.00001v{version}</id><summary>{comment}</summary></entry></feed>"


@pytest.mark.asyncio
async def test_new_version_says_which_quotes_are_gone(repo: Repository, monkeypatch: pytest.MonkeyPatch) -> None:
    paper = _paper(repo, "Heating", arxiv_id="2101.00001")
    repo.replace_pages(paper.id, [(1, FIRST)])
    for text in ("Energy use fell by 21.4% in the winter trial.", "The model has 14 states."):
        repo.create_highlight(paper.id, HighlightCreate(page_number=1, color="yellow", text=text, rects=[]))
    _web(monkeypatch, lambda _r: httpx.Response(200, text=_atom(3)))

    async def download(url: str, target: Path) -> bool:
        assert url.endswith("2101.00001v3")
        target.write_bytes(b"pdf")
        return True

    monkeypatch.setattr(alerts, "download_pdf", download)
    new_text = [(1, "A new introduction."), (2, "The model has 14 states. Energy use fell by 12.4% in the winter trial.")]
    monkeypatch.setattr(alerts, "read_page_texts", lambda _path: new_text)

    assert [p.id for p in alerts.papers_to_check(repo)] == [paper.id]
    assert await alerts.check_papers(repo, [paper]) == 1
    assert alerts.papers_to_check(repo) == []  # not again until next week
    (alert,) = alerts.list_alerts(repo)
    assert (alert["kind"], alert["have_version"], alert["latest_version"]) == ("new_version", 1, 3)
    changes = {a["quote"][:9]: (a["change"], a.get("new_page")) for a in alert["affected"]}
    assert changes == {"Energy us": ("gone", None), "The model": ("moved", 2)}
    assert await alerts.check_papers(repo, [paper]) == 0


@pytest.mark.asyncio
async def test_retractions_stay_on_the_evidence(repo: Repository, monkeypatch: pytest.MonkeyPatch) -> None:
    paper = _paper(repo, "Heating", doi="10.1000/retracted")
    repo.replace_pages(paper.id, [(1, FIRST)])
    rag = HybridRAGEngine(repo.db, repo, FakeEmbedder(ready=False))
    await rag.index_paper(paper, [{"title": "Results", "content": FIRST, "page_start": 1, "page_end": 1}])
    repo.replace_pages(paper.id, [(1, FIRST)])
    _web(monkeypatch, _registry)
    assert await alerts.check_papers(repo, [paper]) == 1
    (alert,) = alerts.list_alerts(repo)
    assert alert["serious"] and alert["date"] == "2023-05-01"
    alerts.dismiss_alert(repo, alert["id"])
    assert alerts.list_alerts(repo) == []
    found = await evidence.find_evidence(repo, rag, claim="Energy use fell in winter")
    assert "retraction" in found["passages"][0]["warning"]
    assert found["passages"][0]["literal"] and found["passages"][0]["page"] == 1


@pytest.mark.asyncio
async def test_withdrawn_and_unreachable(repo: Repository, monkeypatch: pytest.MonkeyPatch) -> None:
    paper = _paper(repo, "Heating", arxiv_id="2101.00001")
    _web(monkeypatch, lambda _r: httpx.Response(503))
    assert await alerts.check_papers(repo, [paper]) == 0
    assert alerts.papers_to_check(repo)  # nobody answered, so it is tried again
    _web(monkeypatch, lambda _r: httpx.Response(200, text=_atom(2, "This paper has been withdrawn by the authors.")))
    assert await alerts.check_papers(repo, [paper]) == 1
    assert alerts.list_alerts(repo)[0]["kind"] == "withdrawal"


# ---------- Tables ----------
class FakeRouter:
    def __init__(self, reply: dict[str, Any]) -> None:
        self.reply = reply

    def has_provider(self, _profile: str) -> bool:
        return True

    async def complete(self, **kwargs: Any) -> Any:
        assert "Energy use fell" in kwargs["prompt"]
        return type("R", (), {"text": f"```json\n{json.dumps(self.reply)}\n```"})()


@pytest.mark.asyncio
async def test_a_model_cannot_fill_a_cell_without_a_real_quote(repo: Repository) -> None:
    paper = _paper(repo, "Heating | Rooms")
    rag = HybridRAGEngine(repo.db, repo, FakeEmbedder(ready=False))
    await rag.index_paper(paper, [{"title": "Results", "content": FIRST, "page_start": 1, "page_end": 1}])
    repo.replace_pages(paper.id, [(1, FIRST)])
    table = extraction.create_table(
        repo, paper.project_id, title="Savings",
        columns=[{"label": "Saving", "question": "How much energy use fell"}, {"label": "States", "question": "Energy model states"},
                 {"label": "Cost", "question": "Energy cost"}],
        paper_ids=[paper.id], language="en",
    )
    keys = [c["key"] for c in table["columns"]]
    reply = {"cells": [
        {"column": keys[0], "value": "=21.4%", "quote": "energy use fell by 21.4% in the winter trial"},
        {"column": keys[1], "value": "20", "quote": "The model has 20 states."},
        {"column": keys[2], "value": "not_reported", "quote": ""},
    ]}
    out = await extraction.fill_with_model(repo, rag, FakeRouter(reply), table["id"])  # type: ignore[arg-type]
    assert out["saved"] == 2 and [r["column"] for r in out["rejected"]] == [keys[1]]
    cells = out["table"]["rows"][0]["cells"]
    assert cells[keys[0]]["page"] == 1 and cells[keys[2]]["status"] == "not_reported" and keys[1] not in cells
    assert "'=21.4%" in extraction.export_table(repo, table["id"], "csv")  # a spreadsheet must not run it
    markdown = extraction.export_table(repo, table["id"], "markdown")
    assert "Heating \\| Rooms" in markdown and "(p. 1)" in markdown


@pytest.mark.asyncio
async def test_checking_quotes(repo: Repository) -> None:
    paper = _paper(repo, "Heating")
    rag = HybridRAGEngine(repo.db, repo, FakeEmbedder(ready=False))
    await rag.index_paper(paper, [{"title": "Results", "content": FIRST, "page_start": 1, "page_end": 1}])
    repo.replace_pages(paper.id, [(1, "Cover page of the report."), (2, FIRST)])
    rows = await evidence.check_quotes(repo, rag, [
        {"paper_id": paper.id, "quote": "Energy use fell by 21.4% in the winter trial.", "page": 2},
        {"paper_id": paper.id, "quote": "Energy use fell by 21.4% in the winter trial.", "page": 1},
        {"paper_id": paper.id, "quote": "Energy use fell by 41.2% in the winter trial."},
        {"paper_id": "nope", "quote": "x"},
    ])
    assert [r["status"] for r in rows] == ["literal", "wrong_page", "not_found", "unknown_paper"]
    assert "21.4%" in rows[2]["closest_text"] and rows[2]["closest_page"] == 2


# ---------- Outside sources ----------
def test_arxiv_query_needs_every_word() -> None:
    ask = clients.arxiv_search_expression
    assert ask('graph "message passing" for molecules') == 'all:"message passing" AND all:graph AND all:molecules'
    assert ask("graph molecules", every_word=False) == "all:graph OR all:molecules"
    assert ask("au:hinton AND ti:capsules") == "au:hinton AND ti:capsules"


def test_agreement_between_sources_ranks_higher() -> None:
    def item(title: str, source: str, rank: int) -> dict[str, Any]:
        return {"title": title, "authors": ["A B"], "year": 2020, "doi": f"10.1/{title[-1]}", "arxiv_id": "", "abstract": "",
                "sources": [source], "source": source, "_rank": rank, "pdf_urls": [], "venue": "", "citation_count": 0}

    merged = merge_candidates([
        item("Only first in one source A", "openalex", 0),
        item("Second in both sources B", "openalex", 1),
        item("Second in both sources B", "arxiv", 1),
    ])
    scores = {m["title"][-1]: m["rank_score"] for m in merged}
    assert scores["B"] > scores["A"]


async def test_an_ai_search_is_repeated_with_the_same_words(repo: Repository, monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.research import review_log

    sent: dict[str, Any] = {}

    async def search(*_args: Any, **kwargs: Any) -> dict[str, Any]:
        sent.update(kwargs)
        return {"source_status": {"arxiv": {"status": "timeout", "count": 0}}, "candidates": []}

    monkeypatch.setattr(review_log, "search_papers", search)
    project = repo.list_projects()[0].id
    first = review_log.record_search(
        repo,
        project,
        query="does occupancy control save energy?",
        params={"mode": "ai", "queries": ["occupancy heating control", "smart thermostat field trial"],
                "sources": ["arxiv"], "year_from": 2020},
        source_status={"arxiv": {"status": "ok", "count": 1}},
        candidates=[{"title": "A field trial of occupancy control", "doi": "10.1234/a"}],
    )
    again = await review_log.repeat_search(repo, None, project, first["id"])  # type: ignore[arg-type]
    assert sent["queries"] == ["occupancy heating control", "smart thermostat field trial"]
    assert sent["sources"] == ["arxiv"] and sent["year_from"] == 2020 and sent["mode"] == "keyword"
    assert again["repeats"] == first["id"] and "arxiv" in again["warning"]
