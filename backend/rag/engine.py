from __future__ import annotations

import re
import struct
from collections import Counter
from typing import Any

import numpy as np
from sklearn.cluster import KMeans

from backend.db.database import Database
from backend.db.models import SearchHit, TopicGroupCreate, TopicGroupOut
from backend.db.repositories import Repository
from backend.ingestion.chunker import ChunkDraft
from backend.ingestion.parser import clean_extracted_text
from backend.rag.embeddings import EmbeddingService

STOPWORDS = {
    "the", "and", "for", "with", "that", "this", "from", "are", "was", "were", "have", "has",
    "into", "using", "based", "via", "towards", "toward", "paper", "study", "approach", "method",
    "model", "models", "system", "systems", "analysis", "results", "data", "performance", "learning",
    "para", "con", "los", "las", "del", "una", "uno", "sobre", "entre", "como", "mediante",
}
TOPIC_PALETTE = ["#0A84FF", "#30D158", "#FF9F0A", "#BF5AF2", "#FF375F", "#64D2FF", "#AC8E68"]


def _serialize_f32(vec: np.ndarray) -> bytes:
    arr = vec.astype(np.float32).tolist()
    return struct.pack(f"{len(arr)}f", *arr)


def _deserialize_f32(blob: bytes, dim: int) -> np.ndarray:
    return np.frombuffer(blob, dtype=np.float32, count=dim)


def _sanitize_fts_query(query: str) -> str:
    tokens = re.findall(r"[A-Za-z0-9áéíóúüñÁÉÍÓÚÜÑ]{2,}", query)
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens[:16])


class HybridRAGEngine:
    """Hybrid RAG combining sqlite-vec vector search + FTS5 BM25 via RRF + Parent-Child window expansion."""

    def __init__(self, db: Database, repo: Repository, embedder: EmbeddingService | None = None) -> None:
        self.db = db
        self.repo = repo
        self.embedder = embedder or EmbeddingService(dim=db.embedding_dim)

    async def index_paper(self, paper_id: str, chunks: list[ChunkDraft]) -> int:
        app_settings = self.repo.get_all_settings()
        vectors = await self.embedder.embed_batch([c.embedded_text for c in chunks], app_settings)

        with self.db.connection() as conn:
            # Remove prior index for this paper
            old_ids = [
                r["id"] for r in conn.execute("SELECT id FROM chunks WHERE paper_id = ?", (paper_id,)).fetchall()
            ]
            conn.execute("DELETE FROM chunks_fts WHERE paper_id = ?", (paper_id,))
            conn.execute("DELETE FROM chunk_vectors WHERE paper_id = ?", (paper_id,))
            if self.db.vec_available:
                for oid in old_ids:
                    conn.execute("DELETE FROM vec_chunks WHERE chunk_id = ?", (oid,))
            conn.execute("DELETE FROM chunks WHERE paper_id = ?", (paper_id,))

            for chunk, vec in zip(chunks, vectors, strict=True):
                conn.execute(
                    """
                    INSERT INTO chunks (id, paper_id, page_number, section_title, chunk_type, content, embedded_text, chunk_index)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk.id,
                        chunk.paper_id,
                        chunk.page_number,
                        chunk.section_title,
                        chunk.chunk_type,
                        chunk.content,
                        chunk.embedded_text,
                        chunk.chunk_index,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO chunks_fts (chunk_id, paper_id, section_title, content, embedded_text)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        chunk.id,
                        chunk.paper_id,
                        chunk.section_title,
                        chunk.content,
                        chunk.embedded_text,
                    ),
                )
                blob = _serialize_f32(vec)
                conn.execute(
                    """
                    INSERT INTO chunk_vectors (chunk_id, paper_id, embedding, dim)
                    VALUES (?, ?, ?, ?)
                    """,
                    (chunk.id, chunk.paper_id, blob, int(vec.shape[0])),
                )
                if self.db.vec_available:
                    conn.execute(
                        "INSERT INTO vec_chunks (chunk_id, embedding) VALUES (?, ?)",
                        (chunk.id, blob),
                    )
            conn.execute("UPDATE papers SET is_indexed = 1 WHERE id = ?", (paper_id,))
        return len(chunks)

    def _allowed_paper_ids(
        self,
        *,
        project_id: str | None = None,
        paper_id: str | None = None,
        group_id: str | None = None,
    ) -> set[str] | None:
        if paper_id:
            return {paper_id}
        if group_id:
            papers = self.repo.list_papers(group_id=group_id)
            return {p.id for p in papers}
        if project_id:
            papers = self.repo.list_papers(project_id=project_id)
            return {p.id for p in papers}
        return None

    async def hybrid_search(
        self,
        *,
        query: str,
        project_id: str | None = None,
        paper_id: str | None = None,
        group_id: str | None = None,
        top_k: int = 8,
        expand_window: bool = True,
    ) -> list[SearchHit]:
        allowed = self._allowed_paper_ids(project_id=project_id, paper_id=paper_id, group_id=group_id)
        if allowed is not None and not allowed:
            return []

        app_settings = self.repo.get_all_settings()
        q_vec = await self.embedder.embed_text(query, app_settings)
        q_blob = _serialize_f32(q_vec)

        vec_ranks: dict[str, int] = {}
        bm25_ranks: dict[str, int] = {}

        with self.db.connection() as conn:
            # 1. Vector search (sqlite-vec or numpy cosine fallback)
            vec_candidates: list[tuple[str, float]] = []
            if self.db.vec_available and allowed is None:
                try:
                    rows = conn.execute(
                        """
                        SELECT chunk_id, distance
                        FROM vec_chunks
                        WHERE embedding MATCH ? AND k = ?
                        ORDER BY distance ASC
                        """,
                        (q_blob, max(top_k * 4, 24)),
                    ).fetchall()
                    vec_candidates = [(r["chunk_id"], float(-r["distance"])) for r in rows]
                except Exception:
                    vec_candidates = []

            if not vec_candidates:
                if allowed is not None:
                    placeholders = ",".join("?" for _ in allowed)
                    vrows = conn.execute(
                        f"SELECT chunk_id, embedding, dim FROM chunk_vectors WHERE paper_id IN ({placeholders})",
                        list(allowed),
                    ).fetchall()
                else:
                    vrows = conn.execute("SELECT chunk_id, embedding, dim FROM chunk_vectors").fetchall()

                scored: list[tuple[str, float]] = []
                for vr in vrows:
                    vec = _deserialize_f32(vr["embedding"], int(vr["dim"]))
                    sim = float(np.dot(q_vec, vec))
                    scored.append((vr["chunk_id"], sim))
                scored.sort(key=lambda x: x[1], reverse=True)
                vec_candidates = scored[: max(top_k * 4, 24)]

            for rank, (cid, _) in enumerate(vec_candidates, start=1):
                vec_ranks[cid] = rank

            # 2. Lexical FTS5 BM25 search
            fts_query = _sanitize_fts_query(query)
            if fts_query:
                try:
                    if allowed is not None:
                        placeholders = ",".join("?" for _ in allowed)
                        frows = conn.execute(
                            f"""
                            SELECT chunk_id, bm25(chunks_fts) AS rank_score
                            FROM chunks_fts
                            WHERE chunks_fts MATCH ? AND paper_id IN ({placeholders})
                            ORDER BY rank_score ASC
                            LIMIT ?
                            """,
                            [fts_query, *list(allowed), max(top_k * 4, 24)],
                        ).fetchall()
                    else:
                        frows = conn.execute(
                            """
                            SELECT chunk_id, bm25(chunks_fts) AS rank_score
                            FROM chunks_fts
                            WHERE chunks_fts MATCH ?
                            ORDER BY rank_score ASC
                            LIMIT ?
                            """,
                            (fts_query, max(top_k * 4, 24)),
                        ).fetchall()
                    for rank, fr in enumerate(frows, start=1):
                        bm25_ranks[fr["chunk_id"]] = rank
                except Exception:
                    pass

            # 3. Reciprocal Rank Fusion (RRF)
            rrf_k = 60.0
            all_ids = set(vec_ranks.keys()) | set(bm25_ranks.keys())
            fused: list[tuple[str, float]] = []
            for cid in all_ids:
                score = 0.0
                if cid in vec_ranks:
                    score += 1.0 / (rrf_k + vec_ranks[cid])
                if cid in bm25_ranks:
                    score += 1.0 / (rrf_k + bm25_ranks[cid])
                fused.append((cid, score))
            fused.sort(key=lambda x: x[1], reverse=True)
            top_ids = fused[:top_k]

            if not top_ids:
                return []

            # Fetch chunk metadata & Parent-Child adjacent window expansion
            hits: list[SearchHit] = []
            for cid, score in top_ids:
                row = conn.execute(
                    """
                    SELECT c.*, p.title AS paper_title
                    FROM chunks c
                    JOIN papers p ON p.id = c.paper_id
                    WHERE c.id = ?
                    """,
                    (cid,),
                ).fetchone()
                if not row:
                    continue
                if allowed is not None and row["paper_id"] not in allowed:
                    continue

                window_context = row["content"]
                if expand_window:
                    neighbors = conn.execute(
                        """
                        SELECT content, chunk_index
                        FROM chunks
                        WHERE paper_id = ?
                          AND section_title = ?
                          AND chunk_index BETWEEN ? AND ?
                        ORDER BY chunk_index ASC
                        """,
                        (
                            row["paper_id"],
                            row["section_title"],
                            int(row["chunk_index"]) - 1,
                            int(row["chunk_index"]) + 1,
                        ),
                    ).fetchall()
                    if neighbors:
                        window_context = "\n\n".join(n["content"] for n in neighbors)

                hits.append(
                    SearchHit(
                        chunk_id=row["id"],
                        paper_id=row["paper_id"],
                        paper_title=row["paper_title"],
                        page_number=int(row["page_number"] or 1),
                        section_title=row["section_title"] or "",
                        chunk_type=row["chunk_type"] or "text",
                        # Cleaned on read too: rows indexed earlier still carry markup.
                        content=clean_extracted_text(row["content"]),
                        score=round(score, 6),
                        window_context=clean_extracted_text(window_context),
                    )
                )
            return hits

    async def auto_cluster_project(
        self, project_id: str, name_generator: Any | None = None
    ) -> list[TopicGroupOut]:
        """Semantic clustering over project paper embeddings to create AI topic groups."""
        papers = self.repo.list_papers(project_id=project_id)
        if not papers:
            return []

        app_settings = self.repo.get_all_settings()
        paper_vecs: list[np.ndarray] = []

        with self.db.connection() as conn:
            for p in papers:
                vrows = conn.execute(
                    "SELECT embedding, dim FROM chunk_vectors WHERE paper_id = ? LIMIT 25",
                    (p.id,),
                ).fetchall()
                if vrows:
                    mats = [_deserialize_f32(r["embedding"], int(r["dim"])) for r in vrows]
                    mean_vec = np.mean(np.stack(mats, axis=0), axis=0)
                    norm = float(np.linalg.norm(mean_vec))
                    paper_vecs.append(mean_vec / norm if norm > 1e-8 else mean_vec)
                else:
                    seed_text = f"{p.title}. {p.short_summary} {p.abstract}"
                    paper_vecs.append(await self.embedder.embed_text(seed_text, app_settings))

        n = len(papers)
        if n == 1:
            labels = [0]
            k = 1
        else:
            k = min(max(2, int(round(np.sqrt(n)))), min(6, n))
            mat = np.stack(paper_vecs, axis=0)
            km = KMeans(n_clusters=k, n_init=10, random_state=42)
            labels = km.fit_predict(mat).tolist()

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
