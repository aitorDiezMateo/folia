"""Measures Folia's own search on public scientific test sets.

    uv run --project backend --with pyarrow python -m backend.evals.retrieval --suite ci

Every document goes through the real index and every question through ``hybrid_search``, in a
throwaway library. Your own library is never opened.

Suites
  ci        300-document sample of SciFact, English and Spanish. A few minutes; fails on big drops.
  heldout   SciFact (300 claims, 5,183 abstracts), SCIDOCS EN/ES, SciFact ES and QASPER test.
            None of them set a parameter. Only QASPER test was never looked at while choosing
            the model (see docs/search-benchmarks.md).
"""

from __future__ import annotations

import argparse
import asyncio
import inspect
import json
import math
import random
import sys
import tempfile
import time
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

HF = "https://huggingface.co/datasets"
CACHE = Path(__file__).resolve().parent / ".cache"
#: Lowest acceptable nDCG@10 for the ci suite, well under what we measure: it catches breakage,
#: not noise. (measured: see docs/search-benchmarks.md)
CI_FLOORS = {"semantic": {"en": 0.88, "es": 0.82}, "fulltext": {"en": 0.80, "es": 0.33}}


@dataclass
class Task:
    name: str
    #: id, title, [(section title, text)]
    documents: list[tuple[str, str, list[tuple[str, str]]]]
    #: By language: question, relevant document ids (or evidence paragraphs), document to search
    #: in (None for the whole library).
    questions: dict[str, list[tuple[str, set[str], str | None]]] = field(default_factory=dict)
    passages: bool = False


def _fetch(repo: str, path: str) -> Path:
    target = CACHE / repo.replace("/", "__") / path
    if not target.is_file():
        target.parent.mkdir(parents=True, exist_ok=True)
        resp = httpx.get(f"{HF}/{repo}/resolve/{path}", follow_redirects=True, timeout=120.0)
        resp.raise_for_status()
        target.write_bytes(resp.content)
    return target


def _rows(repo: str, path: str) -> list[dict[str, Any]]:
    file = _fetch(repo, path)
    if file.suffix == ".jsonl":
        return [json.loads(line) for line in file.read_text(encoding="utf-8").splitlines() if line]
    import pyarrow.parquet as pq

    return pq.read_table(file).to_pylist()


def _nano(name: str, languages: tuple[str, ...]) -> Task:
    repo = f"zeta-alpha-ai/Nano{name}"
    part = "train-00000-of-00001.parquet"
    relevant: dict[str, set[str]] = defaultdict(set)
    for row in _rows(repo, f"main/qrels/{part}"):
        relevant[row["query-id"]].add(row["corpus-id"])
    questions = {}
    for language in languages:
        if language == "es":
            rows = _rows("lightonai/NanoBEIR-es", f"main/queries/Nano{name}-00000-of-00001.parquet")
        else:
            rows = _rows(repo, f"main/queries/{part}")
        questions[language] = [(q["text"], relevant[q["_id"]], None) for q in rows]
    documents = [
        (d["_id"], "", [("Abstract", d["text"])]) for d in _rows(repo, f"main/corpus/{part}")
    ]
    return Task(name, documents, questions)


def _scifact() -> Task:
    relevant: dict[str, set[str]] = defaultdict(set)
    for row in _rows("mteb/scifact", "main/qrels/test.jsonl"):
        if float(row["score"]) > 0:
            relevant[row["query-id"]].add(row["corpus-id"])
    documents = [
        (d["_id"], d.get("title") or "", [("Abstract", d["text"])])
        for d in _rows("mteb/scifact", "main/corpus.jsonl")
    ]
    queries = _rows("mteb/scifact", "main/queries.jsonl")
    return Task(
        "SciFact full",
        documents,
        {"en": [(q["text"], relevant[q["_id"]], None) for q in queries if q["_id"] in relevant]},
    )


def _qasper(limit: int | None) -> Task:
    """Questions about whole papers; the right answer is the paragraph annotators marked."""
    documents, questions = [], []
    for paper in _rows("allenai/qasper", "refs%2Fconvert%2Fparquet/qasper/test/0000.parquet")[:limit]:
        body = paper["full_text"]
        sections = [("Abstract", paper["abstract"])]
        for title, paragraphs in zip(body["section_name"], body["paragraphs"], strict=True):
            text = "\n\n".join(p.strip() for p in paragraphs if p.strip())
            sections.append(((title or "Section").replace(" ::: ", " > "), text))
        documents.append((paper["id"], paper["title"], sections))
        for question, answers in zip(paper["qas"]["question"], paper["qas"]["answers"], strict=True):
            evidence = {
                e.strip()
                for a in answers["answer"]
                for e in a["evidence"]
                if not e.startswith("FLOAT SELECTED") and len(e.strip()) > 30
            }
            if evidence:
                questions.append((question, evidence, paper["id"]))
    return Task("QASPER test", documents, {"en": questions}, passages=True)


def _sample(task: Task, size: int) -> Task:
    """Every relevant document plus random others, so a slow computer finishes in minutes."""
    needed = set().union(*(gold for rows in task.questions.values() for _, gold, _ in rows))
    rest = [d for d in task.documents if d[0] not in needed]
    random.Random(7).shuffle(rest)
    kept = [d for d in task.documents if d[0] in needed]
    return Task(task.name, kept + rest[: max(0, size - len(kept))], task.questions)


def _ndcg(ranked: list[str], gold: set[str], k: int = 10) -> float:
    gain = sum(1 / math.log2(i + 2) for i, doc in enumerate(ranked[:k]) if doc in gold)
    return gain / sum(1 / math.log2(i + 2) for i in range(min(k, len(gold))))


def _letters(text: str) -> str:
    return "".join(ch for ch in text.lower() if ch.isalnum())


async def _build(task: Task, db: Any, repo: Any, engine: Any) -> dict[str, str]:
    """Indexes the documents; returns Folia paper id -> test-set document id."""
    project = repo.list_projects()[0].id
    current = "sections" in inspect.signature(engine.index_paper).parameters
    ids: dict[str, str] = {}
    for doc_id, title, sections in task.documents:
        paper = repo.create_paper(
            project_id=project, title=title, authors=[], year=None, doi="", arxiv_id="", venue="",
            abstract="", csl_json={}, file_path="", short_summary="", page_count=1,
            parsed_markdown="", is_indexed=False,
        )
        ids[paper.id] = doc_id
        rows = [{"title": t, "content": c, "page_start": 1, "page_end": 1} for t, c in sections]
        if current:
            await engine.index_paper(paper, rows)
        else:  # the 1.0 search engine, measured with the same questions
            from backend.ingestion.chunker import chunk_paper_sections

            await engine.index_paper(
                paper.id,
                chunk_paper_sections(paper_id=paper.id, paper_title=title, year=None, sections=rows),
            )
    if current and engine.embedder.status(repo.get_all_settings()).ready:
        while await engine.embed_pending(limit=64):
            pass
    return ids


async def run_task(
    task: Task, *, provider: str | None = None, model: str = ""
) -> list[dict[str, Any]]:
    from backend.db.database import Database
    from backend.db.repositories import Repository
    from backend.rag.engine import HybridRAGEngine

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        db = Database(Path(folder) / "eval.db")
        repo = Repository(db)
        if provider:
            repo.update_settings({"embeddings": {"provider": provider, "model": model}})
        engine = HybridRAGEngine(db, repo)
        started = time.perf_counter()
        ids = await _build(task, db, repo, engine)
        built = time.perf_counter() - started
        papers = {doc: pid for pid, doc in ids.items()}
        return [
            {
                "task": f"{task.name} {language}",
                "documents": len(task.documents),
                "questions": len(questions),
                "index_seconds": round(built, 1),
                **await _ask(engine, questions, ids, papers, passages=task.passages),
            }
            for language, questions in task.questions.items()
        ]


async def _ask(
    engine: Any,
    questions: list[tuple[str, set[str], str | None]],
    ids: dict[str, str],
    papers: dict[str, str],
    *,
    passages: bool,
) -> dict[str, Any]:
    scores: dict[str, list[float]] = defaultdict(list)
    started = time.perf_counter()
    for question, gold, inside in questions:
        hits = await engine.hybrid_search(
            query=question,
            paper_id=papers[inside] if inside else None,
            top_k=20,
            expand_window=False,
        )
        if not passages:
            ranked = list(dict.fromkeys(ids[h.paper_id] for h in hits))
            scores["ndcg@10"].append(_ndcg(ranked, gold))
            scores["recall@5"].append(len(set(ranked[:5]) & gold) / len(gold))
            continue
        wanted = {_letters(g) for g in gold}
        texts = [_letters(h.content) for h in hits]
        # A long paragraph can be split: count it from its first half.
        found = [{w for w in wanted if w[: max(30, len(w) // 2)] in t} for t in texts]
        first = next((i for i, f in enumerate(found) if f), None)
        scores["mrr"].append(0.0 if first is None else 1 / (first + 1))
        budget, got = 8000, set()
        for hit, match in zip(hits, found, strict=True):
            if budget <= 0:
                break
            budget -= len(hit.content)
            got |= match
        scores["evidence_in_8000_chars"].append(len(got) / len(wanted))
    return {
        **{k: round(sum(v) / len(v), 4) for k, v in scores.items()},
        "ms_per_question": round(1000 * (time.perf_counter() - started) / len(questions), 1),
        "per_question": {k: [round(x, 4) for x in v] for k, v in scores.items()},
    }


def _tasks(suite: str, papers: int | None) -> Iterator[Task]:
    if suite == "ci":
        yield _sample(_nano("SciFact", ("en", "es")), 300)
        return
    yield _scifact()
    yield _nano("SciFact", ("es",))
    yield _nano("SCIDOCS", ("en", "es"))
    yield _qasper(papers)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--suite", choices=["ci", "heldout"], default="ci")
    parser.add_argument("--provider", help="local, ollama, openai or none (full text only)")
    parser.add_argument("--model", default="", help="embedding model for the chosen provider")
    parser.add_argument("--only", default="", help="run only tasks whose name contains this")
    parser.add_argument("--qasper-papers", type=int, default=None)
    parser.add_argument("--json", type=Path, help="write full results to this file")
    args = parser.parse_args()

    results, failed = [], False
    mode = "fulltext" if args.provider == "none" else "semantic"
    for task in _tasks(args.suite, args.qasper_papers):
        if args.only.lower() not in task.name.lower():
            continue
        for result in asyncio.run(run_task(task, provider=args.provider, model=args.model)):
            results.append(result)
            print(json.dumps({k: v for k, v in result.items() if k != "per_question"}), flush=True)
            if args.suite == "ci":
                floor = CI_FLOORS[mode][result["task"].split()[-1]]
                if result["ndcg@10"] < floor:
                    failed = True
                    print(f"FAILED: nDCG@10 {result['ndcg@10']} is under {floor}", file=sys.stderr)
    if args.json:
        args.json.write_text(json.dumps(results, indent=1), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
