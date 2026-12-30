from __future__ import annotations

import asyncio
import logging
import math
import re
import sqlite3
import threading
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import numpy as np

from backend.db.database import INDEX_VERSION, Database
from backend.db.models import PaperOut, SearchHit, TopicGroupCreate, TopicGroupOut
from backend.db.repositories import Repository
from backend.ingestion.chunker import chunk_paper_sections
from backend.ingestion.parser import clean_extracted_text, read_page_texts
from backend.rag.embeddings import EmbeddingService
from backend.rag.fulltext import fulltext_scores
from backend.rag.local_models import ModelUnavailable

logger = logging.getLogger(__name__)
Relevance = Literal["high", "medium", "low"]

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "have", "has",
    "into", "using", "based", "via", "towards", "toward", "paper", "study", "approach", "method",
    "model", "models", "system", "systems", "analysis", "results", "data", "performance", "learning",
    "para", "con", "los", "las", "del", "una", "uno", "sobre", "entre", "como", "mediante",
}
TOPIC_PALETTE = ["#0A84FF", "#30D158", "#FF9F0A", "#BF5AF2", "#FF375F", "#64D2FF", "#AC8E68"]


#: Weight of the full-text score (0..1) against vector similarity in standard deviations.
#: Chosen on NFCorpus, ClimateFEVER, NQ, HotpotQA and QASPER dev; see docs/search-benchmarks.md.
FULLTEXT_WEIGHT = 3.0
#: Cosine similarity from which a passage is clearly / possibly about the query, per model.
#: "high" is what a library about something else almost never reaches, and "medium" what nine in ten
#: right answers do (ClimateFEVER and NFCorpus, English and Spanish).
RELEVANCE = {"local:embeddinggemma-2": (0.71, 0.64), "local:bekko-a8m": (0.42, 0.31)}
_DEFAULT_RELEVANCE = (0.55, 0.40)
_CANDIDATES = 200
_MIN_SPREAD = 0.03


@dataclass(frozen=True)
class _VectorTable:
    version: int
    chunk_ids: list[str]
    paper_ids: np.ndarray
    matrix: np.ndarray


_tables: dict[tuple[str, str], _VectorTable] = {}
_tables_lock = threading.Lock()


class HybridRAGEngine:
    """Passage search: full text plus vectors, with each passage's page and neighbours."""

    def __init__(self, db: Database, repo: Repository, embedder: EmbeddingService | None = None) -> None:
        self.db = db
        self.repo = repo
        self.embedder = embedder or EmbeddingService()

    # ---------- Indexing ----------
    async def index_paper(self, paper: PaperOut, sections: list[dict[str, Any]]) -> int:
        """Makes a paper searchable by text at once; vectors follow from ``embed_pending``."""
        pages: list[tuple[int, str]] = []
        path = Path(paper.file_path)
        if "metadata-only" not in paper.tags and path.is_file():
            try:
                pages = await asyncio.to_thread(read_page_texts, path)
            except Exception as exc:
                logger.warning("Page text of %s could not be read: %s", paper.id, exc)
        self.repo.replace_pages(paper.id, pages)
        chunks = await asyncio.to_thread(
            chunk_paper_sections,
            paper_id=paper.id,
            paper_title=paper.title,
            year=paper.year,
            sections=sections,
            pages=pages,
        )
        with self.db.connection() as conn:
            conn.execute("DELETE FROM chunks_fts WHERE paper_id = ?", (paper.id,))
            conn.execute("DELETE FROM chunks WHERE paper_id = ?", (paper.id,))  # vectors cascade
            conn.executemany(
                """
                INSERT INTO chunks (id, paper_id, page_number, page_end, section_title, chunk_type,
                                    content, embedded_text, chunk_index)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    (c.id, c.paper_id, c.page_number, c.page_end, c.section_title, c.chunk_type,
                     c.content, c.embedded_text, c.chunk_index)
                    for c in chunks
                ],
            )
            conn.executemany(
                "INSERT INTO chunks_fts (chunk_id, paper_id, paper_title, section_title, content) "
                "VALUES (?, ?, ?, ?, ?)",
                [(c.id, c.paper_id, paper.title, c.section_title, c.content) for c in chunks],
            )
            conn.execute(
                "UPDATE papers SET is_indexed = 1, index_version = ? WHERE id = ?",
                (INDEX_VERSION, paper.id),
            )
        return len(chunks)

    def outdated_paper_ids(self) -> list[str]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT id FROM papers WHERE is_indexed = 1 AND index_version < ?", (INDEX_VERSION,)
            ).fetchall()
            return [r["id"] for r in rows]

    async def reindex_paper(self, paper_id: str) -> int:
        paper = self.repo.get_paper(paper_id)
        if paper is None:
            return 0
        sections = [s.model_dump() for s in self.repo.list_sections(paper_id)]
        return await self.index_paper(paper, sections)

    def vector_progress(self, model_key: str) -> tuple[int, int]:
        """Passages with a vector from this model, and passages that should have one."""
        with self.db.connection() as conn:
            done = conn.execute(
                "SELECT COUNT(*) FROM chunk_vectors WHERE model = ?", (model_key,)
            ).fetchone()[0]
            total = conn.execute(
                "SELECT COUNT(*) FROM chunks WHERE chunk_type != 'reference'"
            ).fetchone()[0]
        return int(done), int(total)

    async def embed_pending(self, limit: int = 8, paper_id: str | None = None) -> int:
        """Computes missing vectors for up to ``limit`` passages, newest papers first."""
        app_settings = self.repo.get_all_settings()
        status = self.embedder.status(app_settings)
        if not status.ready:
            raise ModelUnavailable(status.reason)
        with self.db.connection() as conn:
            rows = conn.execute(
                f"""
                SELECT c.id, c.paper_id, c.embedded_text
                FROM chunks c
                LEFT JOIN chunk_vectors v ON v.chunk_id = c.id AND v.model = ?
                WHERE v.chunk_id IS NULL AND c.chunk_type != 'reference'
                {"AND c.paper_id = ?" if paper_id else ""}
                ORDER BY c.rowid DESC LIMIT ?
                """,
                [status.model_key, *([paper_id] if paper_id else []), limit],
            ).fetchall()
        if not rows:
            return 0
        vectors = await self.embedder.embed_documents([r["embedded_text"] for r in rows], app_settings)
        with self.db.connection() as conn:
            for row, vec in zip(rows, vectors, strict=True):
                # The paper may have been deleted or rebuilt while the model was running.
                conn.execute(
                    """
                    INSERT OR REPLACE INTO chunk_vectors (chunk_id, paper_id, embedding, dim, model)
                    SELECT id, paper_id, ?, ?, ? FROM chunks WHERE id = ?
                    """,
                    (vec.astype(np.float32).tobytes(), int(vec.shape[0]), status.model_key, row["id"]),
                )
        return len(rows)

    def _vector_table(self, conn: sqlite3.Connection, model_key: str) -> _VectorTable | None:
        key = (str(self.db.db_path), model_key)
        version = int(conn.execute("SELECT version FROM index_state WHERE id = 1").fetchone()[0])
        with _tables_lock:
            cached = _tables.get(key)
            if cached and cached.version == version:
                return cached
        rows = conn.execute(
            "SELECT chunk_id, paper_id, embedding FROM chunk_vectors WHERE model = ?", (model_key,)
        ).fetchall()
        if not rows:
            return None
        table = _VectorTable(
            version=version,
            chunk_ids=[r["chunk_id"] for r in rows],
            paper_ids=np.array([r["paper_id"] for r in rows]),
            matrix=np.frombuffer(b"".join(r["embedding"] for r in rows), dtype=np.float32).reshape(
                len(rows), -1
            ),
        )
        with _tables_lock:
            _tables[key] = table
        return table

    # ---------- Search ----------
    def _allowed_paper_ids(
        self,
        *,
        project_id: str | None = None,
        paper_id: str | None = None,
        group_id: str | None = None,
    ) -> set[str] | None:
        if paper_id:
            return {paper_id}
        with self.db.connection() as conn:
            if group_id:
                rows = conn.execute(
                    "SELECT paper_id AS id FROM paper_groups WHERE group_id = ?", (group_id,)
                ).fetchall()
            elif project_id:
                rows = conn.execute(
                    "SELECT id FROM papers WHERE project_id = ?", (project_id,)
                ).fetchall()
            else:
                return None
        return {r["id"] for r in rows}

    async def hybrid_search(
        self,
        *,
        query: str,
        project_id: str | None = None,
        paper_id: str | None = None,
        group_id: str | None = None,
        top_k: int = 8,
        expand_window: bool = True,
        include_references: bool = False,
        exclude_chunk_ids: set[str] | None = None,
    ) -> list[SearchHit]:
        allowed = self._allowed_paper_ids(project_id=project_id, paper_id=paper_id, group_id=group_id)
        if allowed is not None and not allowed:
            return []

        app_settings = self.repo.get_all_settings()
        model_key = self.embedder.status(app_settings).model_key
        q_vec: np.ndarray | None = None
        try:
            q_vec = await self.embedder.embed_query(query, app_settings)
        except ModelUnavailable:
            pass  # full text alone; the settings page says why

        with self.db.connection() as conn:
            lexical = fulltext_scores(conn, query, allowed, _CANDIDATES)
            cosine: dict[str, float] = {}
            combined = {cid: FULLTEXT_WEIGHT * score for cid, score in lexical.items()}
            table = self._vector_table(conn, model_key) if q_vec is not None else None
            if table is not None and q_vec is not None and table.matrix.shape[1] == q_vec.shape[0]:
                rows = (
                    np.arange(len(table.chunk_ids))
                    if allowed is None
                    else np.flatnonzero(np.isin(table.paper_ids, list(allowed)))
                )
                if rows.size:
                    sims = table.matrix[rows] @ q_vec
                    mean = float(sims.mean())
                    spread = max(float(sims.std()), _MIN_SPREAD)
                    best = set(np.argsort(-sims)[:_CANDIDATES].tolist())
                    for i, row in enumerate(rows):
                        cid = table.chunk_ids[int(row)]
                        if i in best or cid in combined:
                            cosine[cid] = float(sims[i])
                            combined[cid] = combined.get(cid, 0.0) + (cosine[cid] - mean) / spread

            high, medium = RELEVANCE.get(model_key, _DEFAULT_RELEVANCE)
            skip = exclude_chunk_ids or set()
            hits: list[SearchHit] = []
            for cid, score in sorted(combined.items(), key=lambda kv: kv[1], reverse=True):
                if len(hits) >= top_k:
                    break
                if cid in skip:
                    continue
                row = conn.execute(
                    "SELECT c.*, p.title AS paper_title FROM chunks c "
                    "JOIN papers p ON p.id = c.paper_id WHERE c.id = ?",
                    (cid,),
                ).fetchone()
                if not row or (row["chunk_type"] == "reference" and not include_references):
                    continue
                sim, words = cosine.get(cid), lexical.get(cid, 0.0)
                if (sim is not None and sim >= high) or words >= 0.6:
                    relevance: Relevance = "high"
                elif (sim is not None and sim >= medium) or words >= 0.3:
                    relevance = "medium"
                else:
                    relevance = "low"
                window = self._window(conn, row) if expand_window else row["content"]
                page = int(row["page_number"] or 1)
                hits.append(
                    SearchHit(
                        chunk_id=cid,
                        paper_id=row["paper_id"],
                        paper_title=row["paper_title"],
                        page_number=page,
                        page_end=max(page, int(row["page_end"] or page)),
                        section_title=row["section_title"] or "",
                        chunk_type=row["chunk_type"] or "text",
                        # Cleaned on read too: rows indexed earlier still carry markup.
                        content=clean_extracted_text(row["content"]),
                        score=round(1.0 / (1.0 + math.exp((3.0 - score) / 1.5)), 4),
                        window_context=clean_extracted_text(window),
                        relevance=relevance,
                        semantic_score=None if sim is None else round(sim, 4),
                        lexical_score=round(words, 4),
                    )
                )
            return hits

    @staticmethod
    def _window(conn: sqlite3.Connection, row: sqlite3.Row) -> str:
        """The passage with its neighbours from the same section."""
        index = int(row["chunk_index"])
        neighbours = conn.execute(
            """
            SELECT content FROM chunks
            WHERE paper_id = ? AND section_title = ? AND chunk_index BETWEEN ? AND ?
            ORDER BY chunk_index
            """,
            (row["paper_id"], row["section_title"], index - 1, index + 1),
        ).fetchall()
        return "\n\n".join(n["content"] for n in neighbours) or row["content"]

    async def _paper_vectors(self, papers: list[PaperOut]) -> np.ndarray:
        """One vector per paper from title and abstract; word weights when there is no model."""
        texts = [f"{p.title}. {p.abstract or p.short_summary}" for p in papers]
        try:
            return await self.embedder.embed_documents(texts, self.repo.get_all_settings())
        except ModelUnavailable:
            from sklearn.feature_extraction.text import TfidfVectorizer

            return (
                TfidfVectorizer(sublinear_tf=True, stop_words=list(STOPWORDS))
                .fit_transform(texts)
                .toarray()
            )

    async def auto_cluster_project(
        self, project_id: str, name_generator: Any | None = None
    ) -> list[TopicGroupOut]:
        """Groups a project's papers by topic."""
        papers = self.repo.list_papers(project_id=project_id)
        if not papers:
            return []

        paper_vecs = await self._paper_vectors(papers)

        n = len(papers)
        if n == 1:
            labels = [0]
            k = 1
        else:
            k = min(max(2, int(round(np.sqrt(n)))), min(6, n))
            from sklearn.cluster import KMeans  # slow to load, and only needed here

            km = KMeans(n_clusters=k, n_init=10, random_state=42)
            labels = km.fit_predict(paper_vecs).tolist()

        # Remove previous AI-generated topic groups in this project
        with self.db.connection() as conn:
            conn.execute(
                "DELETE FROM topic_groups WHERE project_id = ? AND is_ai_generated = 1",
                (project_id,),
            )

        clusters: dict[int, list[Any]] = {}
        for paper, lbl in zip(papers, labels, strict=True):
            clusters.setdefault(int(lbl), []).append(paper)

        created_groups: list[TopicGroupOut] = []
        for idx, (_, cluster_papers) in enumerate(sorted(clusters.items())):
            group_name = ""
            if name_generator is not None:
                try:
                    group_name = await name_generator(cluster_papers)
                except Exception:
                    group_name = ""

            if not group_name:
                # Deterministic keyword extraction fallback
                counter: Counter[str] = Counter()
                for cp in cluster_papers:
                    words = re.findall(r"[A-Za-z]{4,}", f"{cp.title} {cp.short_summary}".lower())
                    for w in words:
                        if w not in STOPWORDS:
                            counter[w] += 1
                top_words = [w.title() for w, _ in counter.most_common(2)]
                group_name = " & ".join(top_words) if top_words else f"Research Cluster {idx + 1}"

            color = TOPIC_PALETTE[idx % len(TOPIC_PALETTE)]
            group = self.repo.create_topic_group(
                project_id,
                TopicGroupCreate(name=group_name, color=color, is_ai_generated=True),
            )
            with self.db.connection() as conn:
                for cp in cluster_papers:
                    conn.execute(
                        "INSERT OR IGNORE INTO paper_groups (paper_id, group_id) VALUES (?, ?)",
                        (cp.id, group.id),
                    )
            group.paper_count = len(cluster_papers)
            created_groups.append(group)

        return created_groups
