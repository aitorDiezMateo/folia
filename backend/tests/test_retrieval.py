"""Passages, their pages, the search index and the local model."""

from __future__ import annotations

import hashlib
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import numpy as np
import pytest

from backend.config import settings
from backend.db.database import INDEX_VERSION, Database
from backend.db.models import PaperOut
from backend.db.repositories import Repository
from backend.ingestion.chunker import MAX_CHARS, MAX_TABLE_CHARS, chunk_paper_sections
from backend.ingestion.pages import PageIndex
from backend.rag import local_models
from backend.rag.embeddings import EmbeddingService, EmbeddingStatus
from backend.rag.engine import HybridRAGEngine
from backend.rag.fulltext import query_terms
from backend.rag.indexer import IndexWorker, index_status
from backend.rag.local_models import LocalModel, ModelDownloader, ModelFile, ModelUnavailable

_HTTP = httpx.Client

# ---------- Pages ----------
PAGES = [
    (1, "Efﬁcient con-\ntrol of buildings\n\nEnergy use is high in cold cli-\nmates, and most of it heats rooms."),
    (2, "We measured twelve buildings.\nEnergy use fell by 21.4% during the winter"),
    (3, "trial, while comfort stayed the same.\nLa calefacción fue más estable."),
]


def test_quotes_are_found_as_printed() -> None:
    index = PageIndex(PAGES)
    hit = index.find_quote("efficient control of buildings")
    assert hit and hit.page_number == 1 and hit.text == "Efﬁcient control of buildings"
    across = index.find_quote("Energy use fell by 21.4% during the winter trial, while comfort stayed the same.")
    assert across and across.page_number == 2 and across.text.endswith("the same.")
    skipped = index.find_quote("We measured twelve buildings [...] during the winter")
    assert skipped and "21.4%" in skipped.text
    assert index.find_quote("la calefaccion fue mas estable")
    assert index.find_quote("Energy use fell by 24.1% during the winter") is None
    assert index.find_quote("the same") is None  # too short to prove anything
    assert not PageIndex([])


def _chunks(content: str, pages: list[tuple[int, str]] | None = None, title: str = "Results") -> list[Any]:
    section = {"title": title, "content": content, "page_start": 1, "page_end": 3}
    return chunk_paper_sections(paper_id="p", paper_title="T", year=2024, sections=[section], pages=pages)


def test_passages_carry_their_real_page() -> None:
    chunks = _chunks("Energy use fell by 21.4% during the winter trial, while comfort stayed the same.", PAGES)
    assert [(c.page_number, c.page_end) for c in chunks] == [(2, 3)]
    assert _chunks("La calefacción fue más estable.", PAGES)[0].page_number == 3


def test_passages_keep_tables_whole_and_references_apart() -> None:
    row = "| office | 21.4 | " + "x" * 60 + " |"
    table = "| place | saving | note |\n|---|---|---|\n" + "\n".join([row] * 60)
    chunks = _chunks(f"The table lists the savings of each building.\n\n{table}\n\nAfter it.")
    tables = [c for c in chunks if c.chunk_type == "table"]
    assert len(tables) > 1 and all(c.content.startswith("| place |") for c in tables)
    assert max(len(c.content) for c in tables) <= MAX_TABLE_CHARS + 200
    assert "lists the savings" in tables[0].embedded_text and "lists the savings" not in tables[0].content
    long = _chunks(" ".join(f"Sentence number {i} says something." for i in range(200)))
    assert len(long) > 3 and max(len(c.content) for c in long) <= MAX_CHARS
    assert {c.chunk_type for c in _chunks("[1] A. Author. A paper.", title="7. References")} == {"reference"}


# ---------- Search ----------
_MEANING = {  # what a bilingual model knows, in three dimensions
    "energy": 0, "energía": 0, "energética": 0, "saving": 0, "ahorro": 0,
    "protein": 1, "proteína": 1, "proteínas": 1, "folding": 1, "plegamiento": 1,
    "traffic": 2, "tráfico": 2, "cars": 2, "coches": 2,
}


class FakeEmbedder(EmbeddingService):
    def __init__(self, key: str = "local:fake", ready: bool = True) -> None:
        self.key, self.ready, self.embedded = key, ready, 0

    def status(self, app_settings: dict[str, Any] | None = None) -> EmbeddingStatus:
        return EmbeddingStatus("local", self.key, self.ready, "" if self.ready else "not_installed")

    async def _embed(self, texts: list[str], app_settings: Any, *, query: bool) -> np.ndarray:
        if not self.ready:
            raise ModelUnavailable("not_installed")
        self.embedded += len(texts)
        rows = np.full((len(texts), 4), 0.01, dtype=np.float32)
        for i, text in enumerate(texts):
            for word in query_terms(text):
                if word in _MEANING:
                    rows[i, _MEANING[word]] += 1
        return rows / np.linalg.norm(rows, axis=1, keepdims=True)


@pytest.fixture()
def repo(tmp_path: Path) -> Repository:
    return Repository(Database(tmp_path / "folia.db"))


def _paper(repo: Repository, title: str, **extra: Any) -> PaperOut:
    base: dict[str, Any] = {
        "project_id": repo.list_projects()[0].id, "title": title, "authors": ["Ada Marsh"], "year": 2024, "doi": "",
        "arxiv_id": "", "venue": "", "abstract": "", "csl_json": {}, "file_path": "", "short_summary": "",
        "page_count": 3, "parsed_markdown": "",
    }
    return repo.create_paper(**{**base, **extra})


async def _library(repo: Repository, embedder: FakeEmbedder) -> tuple[HybridRAGEngine, dict[str, str]]:
    rag = HybridRAGEngine(repo.db, repo, embedder)
    texts = {
        "energy": "Predictive control gave an energy saving of a fifth in every office we measured.",
        "protein": "Protein folding depends on temperature and on the sequence of residues.",
        "traffic": "Traffic lights that count cars shorten the queue at the junction.",
    }
    ids = {}
    for name, text in texts.items():
        paper = _paper(repo, name.title())
        ids[name] = paper.id
        await rag.index_paper(paper, [{"title": "Results", "content": text, "page_start": 1, "page_end": 1}])
    return rag, ids


@pytest.mark.asyncio
async def test_search_by_words_and_by_meaning(repo: Repository) -> None:
    embedder = FakeEmbedder()
    rag, ids = await _library(repo, embedder)
    # New papers are searchable by their words before the model has read them.
    hits = await rag.hybrid_search(query="protein folding")
    assert [h.paper_id for h in hits] == [ids["protein"]]
    assert await rag.hybrid_search(query="ahorro energético") == []

    while await rag.embed_pending(limit=2):
        pass
    assert rag.vector_progress("local:fake") == (3, 3) and embedder.embedded == 5  # three papers, two questions
    for question, wanted in (("plegamiento de proteínas", "protein"), ("coches y tráfico", "traffic"), ("ahorro de energía", "energy")):
        assert (await rag.hybrid_search(query=question))[0].paper_id == ids[wanted]
    best = (await rag.hybrid_search(query="protein folding"))[0]
    assert best.relevance == "high" and best.page_number == 1
    only = await rag.hybrid_search(query="protein folding", paper_id=ids["traffic"])
    assert {h.paper_id for h in only} == {ids["traffic"]} and only[0].relevance == "low"
    assert await rag.hybrid_search(query="x", project_id="nope") == []


@pytest.mark.asyncio
async def test_vectors_of_two_models_are_never_mixed(repo: Repository) -> None:
    rag, _ = await _library(repo, FakeEmbedder())
    await rag.embed_pending(limit=10)
    other = HybridRAGEngine(repo.db, repo, FakeEmbedder("local:other"))
    assert other.vector_progress("local:other") == (0, 3)
    assert await other.hybrid_search(query="ahorro de energía") == []  # nothing from the first model
    assert await other.embed_pending(limit=10) == 3


@pytest.mark.asyncio
async def test_index_worker(repo: Repository) -> None:
    embedder = FakeEmbedder()
    rag, ids = await _library(repo, embedder)
    with repo.db.connection() as conn:
        conn.execute("UPDATE papers SET index_version = 0")
    repo.replace_sections(ids["energy"], [{"title": "Results", "content": "An energy saving.", "level": 1, "page_start": 1, "page_end": 1}])
    worker = IndexWorker()
    steps = 0
    while await worker.step(rag):
        steps += 1
    assert steps == 4 and rag.outdated_paper_ids() == []
    status = index_status(rag)
    assert status["mode"] == "semantic" and status["vectors_done"] == status["vectors_total"]
    embedder.ready = False
    assert index_status(rag)["mode"] == "fulltext"
    with pytest.raises(ModelUnavailable):
        await rag.embed_pending(limit=1)


def test_library_from_1_0_is_upgraded(tmp_path: Path) -> None:
    path = tmp_path / "folia.db"
    repo = Repository(Database(path))
    paper = _paper(repo, "Old Paper")
    raw = sqlite3.connect(path)
    raw.execute(
        "INSERT INTO chunks (id, paper_id, page_number, section_title, chunk_type, content, embedded_text, chunk_index)"
        " VALUES ('c', ?, 1, 'S', 'text', 'Heated rooms', 'x', 0)", (paper.id,)
    )
    raw.execute("INSERT INTO chunk_vectors (chunk_id, paper_id, embedding, dim, model) VALUES ('c', ?, x'00', 1, '')", (paper.id,))
    raw.execute("UPDATE papers SET is_indexed = 1, index_version = 0")
    raw.execute("DROP TABLE chunks_fts")
    raw.execute("CREATE VIRTUAL TABLE chunks_fts USING fts5(chunk_id UNINDEXED, paper_id UNINDEXED, content)")
    raw.execute("UPDATE app_settings SET value_json = '{\"provider\": \"local_hash\"}' WHERE key = 'embeddings'")
    raw.execute(
        "UPDATE app_settings SET value_json = "
        "'{\"require_token_for_mcp\": false, \"daily_agent_budget_usd\": 3.0}' WHERE key = 'agent_security'"
    )
    raw.commit()
    raw.close()

    repo = Repository(Database(path))
    with repo.db.connection() as conn:
        assert conn.execute("SELECT COUNT(*) FROM chunk_vectors").fetchone()[0] == 0
        found = conn.execute("SELECT chunk_id FROM chunks_fts WHERE chunks_fts MATCH 'heating'").fetchall()
        assert [r[0] for r in found] == ["c"]
        assert conn.execute("SELECT index_version FROM papers").fetchone()[0] < INDEX_VERSION
    assert repo.get_all_settings()["embeddings"]["provider"] == "local"
    security = repo.get_all_settings()["agent_security"]
    assert security["require_token_for_mcp"] and security["daily_agent_budget_usd"] == 3.0

    # What the user chooses from now on stays.
    repo.update_settings({"agent_security": {**security, "require_token_for_mcp": False}})
    assert not Repository(Database(path)).get_all_settings()["agent_security"]["require_token_for_mcp"]


# ---------- Model files ----------
def _model(monkeypatch: pytest.MonkeyPatch, data: bytes, sha: str) -> None:
    spec = next(iter(local_models.MODELS.values()))
    fields = {**spec.__dict__, "id": "tiny", "files": (ModelFile("model.onnx", "https://models.test/m", sha, len(data)),)}
    monkeypatch.setitem(local_models.MODELS, "tiny", LocalModel(**fields))
    monkeypatch.setattr(
        local_models.httpx, "Client",
        lambda **kw: _HTTP(transport=httpx.MockTransport(lambda _r: httpx.Response(200, content=data)), **kw),
    )


def test_model_download_checks_what_it_gets(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "data_dir", tmp_path)
    monkeypatch.delenv("FOLIA_MODEL_DIR", raising=False)
    data = b"weights" * 1000
    _model(monkeypatch, data, "0" * 64)
    tampered = ModelDownloader()
    tampered.download("tiny")
    assert "checksum" in tampered.error and not tampered.running
    assert local_models.model_dir("tiny") is None and not list((tmp_path / "models" / "tiny").iterdir())

    _model(monkeypatch, data, hashlib.sha256(data).hexdigest())
    good, done = ModelDownloader(), []
    good.download("tiny", on_done=lambda: done.append(True))
    assert good.error == "" and good.done_bytes == good.total_bytes == len(data) and done
    assert local_models.model_dir("tiny") == tmp_path / "models" / "tiny"


@pytest.mark.skipif(local_models.model_dir(local_models.DEFAULT_MODEL) is None, reason="the model is not installed")
def test_real_model_reads_both_languages() -> None:
    model = local_models.get_embedder(local_models.DEFAULT_MODEL)
    question = model.embed(["¿Cuánta energía ahorra el control predictivo?"], query=True)[0]
    near, far = model.embed([
        "Model predictive control cut the energy used for heating by a fifth.",
        "The sequence of residues determines how a protein folds.",
    ])
    assert question @ near > question @ far + 0.1
