from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from typing import Any

from backend.db.database import DEFAULT_SETTINGS, Database
from backend.db.models import (
    ChatMessageOut,
    CitationChip,
    HighlightCreate,
    HighlightOut,
    HighlightUpdate,
    LivingBlockCreate,
    LivingBlockOut,
    LivingBlockUpdate,
    PaperOut,
    PaperSectionOut,
    PaperUpdate,
    ProjectCreate,
    ProjectOut,
    ProjectUpdate,
    StudioArtifactOut,
    StudioArtifactVersion,
    TopicGroupCreate,
    TopicGroupOut,
    TopicGroupUpdate,
)

# Rolling usage windows reported per provider, as SQLite date modifiers.
_USAGE_WINDOWS = (
    ("h1", "-1 hours"),
    ("h5", "-5 hours"),
    ("h24", "-24 hours"),
    ("d7", "-7 days"),
    ("d30", "-30 days"),
)
_PROVIDER_SUMS = (
    "calls",
    "input_tokens",
    "output_tokens",
    "cache_creation_tokens",
    "cache_read_tokens",
    "estimated_cost_usd",
)


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    return slug or "project"


def _loads(raw: str | None, default: Any) -> Any:
    if not raw:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


class Repository:
    def __init__(self, db: Database) -> None:
        self.db = db

    # ---------- Projects ----------
    def list_projects(self) -> list[ProjectOut]:
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT p.*, (SELECT COUNT(*) FROM papers pa WHERE pa.project_id = p.id) AS paper_count
                FROM projects p
                ORDER BY p.created_at ASC
                """
            ).fetchall()
            return [
                ProjectOut(
                    id=r["id"],
                    name=r["name"],
                    description=r["description"] or "",
                    bib_export_path=r["bib_export_path"] or "",
                    created_at=str(r["created_at"] or ""),
                    paper_count=int(r["paper_count"] or 0),
                )
                for r in rows
            ]

    def get_project(self, project_id: str) -> ProjectOut | None:
        with self.db.connection() as conn:
            r = conn.execute(
                """
                SELECT p.*, (SELECT COUNT(*) FROM papers pa WHERE pa.project_id = p.id) AS paper_count
                FROM projects p WHERE p.id = ?
                """,
                (project_id,),
            ).fetchone()
            if not r:
                return None
            return ProjectOut(
                id=r["id"],
                name=r["name"],
                description=r["description"] or "",
                bib_export_path=r["bib_export_path"] or "",
                created_at=str(r["created_at"] or ""),
                paper_count=int(r["paper_count"] or 0),
            )

    def create_project(self, data: ProjectCreate) -> ProjectOut:
        proj_id = str(uuid.uuid4())
        bib_path = data.bib_export_path or str(
            self.db.db_path.parent / "bib" / f"{_slugify(data.name)}-{proj_id[:6]}.bib"
        )
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO projects (id, name, description, bib_export_path)
                VALUES (?, ?, ?, ?)
                """,
                (proj_id, data.name.strip(), data.description.strip(), bib_path),
            )
        proj = self.get_project(proj_id)
        assert proj is not None
        return proj

    def update_project(self, project_id: str, data: ProjectUpdate) -> ProjectOut | None:
        existing = self.get_project(project_id)
        if not existing:
            return None
        name = data.name.strip() if data.name is not None else existing.name
        description = data.description if data.description is not None else existing.description
        bib_path = data.bib_export_path if data.bib_export_path is not None else existing.bib_export_path
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE projects SET name = ?, description = ?, bib_export_path = ? WHERE id = ?",
                (name, description, bib_path, project_id),
            )
        return self.get_project(project_id)

    def delete_project(self, project_id: str) -> bool:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM projects WHERE id = ?", (project_id,))
            return cur.rowcount > 0

    # ---------- Topic Groups ----------
    def list_topic_groups(self, project_id: str) -> list[TopicGroupOut]:
        with self.db.connection() as conn:
            rows = conn.execute(
                """
                SELECT tg.*, (SELECT COUNT(*) FROM paper_groups pg WHERE pg.group_id = tg.id) AS paper_count
                FROM topic_groups tg
                WHERE tg.project_id = ?
                ORDER BY tg.is_ai_generated ASC, tg.name ASC
                """,
                (project_id,),
            ).fetchall()
            return [
                TopicGroupOut(
                    id=r["id"],
                    project_id=r["project_id"],
                    name=r["name"],
                    color=r["color"] or "#0A84FF",
                    is_ai_generated=bool(r["is_ai_generated"]),
                    paper_count=int(r["paper_count"] or 0),
                )
                for r in rows
            ]

    def create_topic_group(self, project_id: str, data: TopicGroupCreate) -> TopicGroupOut:
        gid = str(uuid.uuid4())
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO topic_groups (id, project_id, name, color, is_ai_generated)
                VALUES (?, ?, ?, ?, ?)
                """,
                (gid, project_id, data.name.strip(), data.color, int(data.is_ai_generated)),
            )
        return TopicGroupOut(
            id=gid,
            project_id=project_id,
            name=data.name.strip(),
            color=data.color,
            is_ai_generated=data.is_ai_generated,
            paper_count=0,
        )

    def update_topic_group(self, group_id: str, data: TopicGroupUpdate) -> TopicGroupOut | None:
        with self.db.connection() as conn:
            r = conn.execute("SELECT * FROM topic_groups WHERE id = ?", (group_id,)).fetchone()
            if not r:
                return None
            name = data.name.strip() if data.name is not None else r["name"]
            color = data.color if data.color is not None else r["color"]
            conn.execute("UPDATE topic_groups SET name = ?, color = ? WHERE id = ?", (name, color, group_id))
            cnt = conn.execute("SELECT COUNT(*) FROM paper_groups WHERE group_id = ?", (group_id,)).fetchone()[0]
            return TopicGroupOut(
                id=group_id,
                project_id=r["project_id"],
                name=name,
                color=color,
                is_ai_generated=bool(r["is_ai_generated"]),
                paper_count=int(cnt),
            )

    def delete_topic_group(self, group_id: str) -> bool:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM topic_groups WHERE id = ?", (group_id,))
            return cur.rowcount > 0

    def assign_paper_groups(self, paper_id: str, group_ids: list[str]) -> list[str]:
        with self.db.connection() as conn:
            conn.execute("DELETE FROM paper_groups WHERE paper_id = ?", (paper_id,))
            for gid in dict.fromkeys(group_ids):
                conn.execute(
                    "INSERT OR IGNORE INTO paper_groups (paper_id, group_id) VALUES (?, ?)",
                    (paper_id, gid),
                )
        return list(dict.fromkeys(group_ids))

    # ---------- Papers ----------
    def _row_to_paper(self, conn: Any, r: Any) -> PaperOut:
        g_rows = conn.execute("SELECT group_id FROM paper_groups WHERE paper_id = ?", (r["id"],)).fetchall()
        return PaperOut(
            id=r["id"],
            project_id=r["project_id"],
            title=r["title"],
            authors=_loads(r["authors_json"], []),
            year=r["year"],
            doi=r["doi"] or "",
            arxiv_id=r["arxiv_id"] or "",
            venue=r["venue"] or "",
            abstract=r["abstract"] or "",
            csl_json=_loads(r["csl_json"], {}),
            file_path=r["file_path"],
            status=r["status"] or "unread",
            short_summary=r["short_summary"] or "",
            quick_notes=r["quick_notes"] or "",
            tags=_loads(r["tags_json"], []),
            page_count=int(r["page_count"] or 0),
            ai_language_override=r["ai_language_override"] or "",
            is_indexed=bool(r["is_indexed"]),
            created_at=str(r["created_at"] or ""),
            group_ids=[g["group_id"] for g in g_rows],
        )

    def list_papers(
        self,
        project_id: str | None = None,
        group_id: str | None = None,
        status: str | None = None,
    ) -> list[PaperOut]:
        with self.db.connection() as conn:
            query = "SELECT DISTINCT p.* FROM papers p"
            params: list[Any] = []
            clauses: list[str] = []
            if group_id:
                query += " JOIN paper_groups pg ON pg.paper_id = p.id"
                clauses.append("pg.group_id = ?")
                params.append(group_id)
            if project_id:
                clauses.append("p.project_id = ?")
                params.append(project_id)
            if status:
                clauses.append("p.status = ?")
                params.append(status)
            if clauses:
                query += " WHERE " + " AND ".join(clauses)
            query += " ORDER BY p.created_at DESC"
            rows = conn.execute(query, params).fetchall()
            return [self._row_to_paper(conn, r) for r in rows]

    def get_paper(self, paper_id: str) -> PaperOut | None:
        with self.db.connection() as conn:
            r = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
            if not r:
                return None
            return self._row_to_paper(conn, r)

    def get_paper_markdown(self, paper_id: str) -> str:
        with self.db.connection() as conn:
            r = conn.execute("SELECT parsed_markdown FROM papers WHERE id = ?", (paper_id,)).fetchone()
            return str(r["parsed_markdown"] or "") if r else ""

    def create_paper(
        self,
        *,
        paper_id: str | None = None,
        project_id: str,
        title: str,
        authors: list[str],
        year: int | None,
        doi: str,
        arxiv_id: str,
        venue: str,
        abstract: str,
        csl_json: dict[str, Any],
        file_path: str,
        short_summary: str,
        page_count: int,
        parsed_markdown: str,
        is_indexed: bool = False,
    ) -> PaperOut:
        pid = paper_id or str(uuid.uuid4())
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO papers (
                    id, project_id, title, authors_json, year, doi, arxiv_id, venue, abstract,
                    csl_json, file_path, status, short_summary, quick_notes, tags_json,
                    page_count, parsed_markdown, is_indexed
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unread', ?, '', '[]', ?, ?, ?)
                """,
                (
                    pid,
                    project_id,
                    title,
                    json.dumps(authors),
                    year,
                    doi,
                    arxiv_id,
                    venue,
                    abstract,
                    json.dumps(csl_json),
                    file_path,
                    short_summary,
                    page_count,
                    parsed_markdown,
                    int(is_indexed),
                ),
            )
        paper = self.get_paper(pid)
        assert paper is not None
        return paper

    def update_paper(self, paper_id: str, data: PaperUpdate) -> PaperOut | None:
        existing = self.get_paper(paper_id)
        if not existing:
            return None
        updates: dict[str, Any] = {}
        if data.title is not None:
            updates["title"] = data.title
        if data.authors is not None:
            updates["authors_json"] = json.dumps(data.authors)
        if data.year is not None:
            updates["year"] = data.year
        if data.doi is not None:
            updates["doi"] = data.doi
        if data.arxiv_id is not None:
            updates["arxiv_id"] = data.arxiv_id
        if data.venue is not None:
            updates["venue"] = data.venue
        if data.abstract is not None:
            updates["abstract"] = data.abstract
        if data.status is not None:
            updates["status"] = data.status
        if data.short_summary is not None:
            updates["short_summary"] = data.short_summary
        if data.quick_notes is not None:
            updates["quick_notes"] = data.quick_notes
        if data.tags is not None:
            updates["tags_json"] = json.dumps(data.tags)
        if data.ai_language_override is not None:
            updates["ai_language_override"] = data.ai_language_override

        with self.db.connection() as conn:
            if updates:
                set_clause = ", ".join(f"{k} = ?" for k in updates)
                conn.execute(f"UPDATE papers SET {set_clause} WHERE id = ?", [*updates.values(), paper_id])
        if data.group_ids is not None:
            self.assign_paper_groups(paper_id, data.group_ids)
        return self.get_paper(paper_id)

    def replace_paper_file(
        self,
        paper_id: str,
        *,
        file_path: str,
        page_count: int,
        parsed_markdown: str,
        csl_json: dict[str, Any],
    ) -> None:
        with self.db.connection() as conn:
            conn.execute(
                """
                UPDATE papers
                SET file_path = ?, page_count = ?, parsed_markdown = ?, csl_json = ?
                WHERE id = ?
                """,
                (file_path, page_count, parsed_markdown, json.dumps(csl_json), paper_id),
            )

    def get_references(self, paper_id: str) -> list[dict[str, Any]] | None:
        """None means references were never extracted for this paper."""
        with self.db.connection() as conn:
            r = conn.execute("SELECT references_json FROM papers WHERE id = ?", (paper_id,)).fetchone()
            if not r or not r["references_json"]:
                return None
            return _loads(r["references_json"], None)

    def set_references(self, paper_id: str, references: list[dict[str, Any]]) -> None:
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE papers SET references_json = ? WHERE id = ?",
                (json.dumps(references, ensure_ascii=False), paper_id),
            )

    def mark_paper_indexed(self, paper_id: str, indexed: bool = True) -> None:
        with self.db.connection() as conn:
            conn.execute("UPDATE papers SET is_indexed = ? WHERE id = ?", (int(indexed), paper_id))

    def delete_paper(self, paper_id: str) -> bool:
        with self.db.connection() as conn:
            conn.execute("DELETE FROM chunks_fts WHERE paper_id = ?", (paper_id,))
            if self.db.vec_available:
                chunk_ids = [
                    r["id"]
                    for r in conn.execute("SELECT id FROM chunks WHERE paper_id = ?", (paper_id,)).fetchall()
                ]
                for cid in chunk_ids:
                    conn.execute("DELETE FROM vec_chunks WHERE chunk_id = ?", (cid,))
            cur = conn.execute("DELETE FROM papers WHERE id = ?", (paper_id,))
            return cur.rowcount > 0

    # ---------- Paper Sections ----------
    def replace_sections(self, paper_id: str, sections: list[dict[str, Any]]) -> list[PaperSectionOut]:
        with self.db.connection() as conn:
            conn.execute("DELETE FROM paper_sections WHERE paper_id = ?", (paper_id,))
            out: list[PaperSectionOut] = []
            for idx, sec in enumerate(sections):
                sid = str(uuid.uuid4())
                section_key = sec.get("section_key") or f"sec-{idx + 1}"
                conn.execute(
                    """
                    INSERT INTO paper_sections (id, paper_id, section_key, title, level, page_start, page_end, content, order_index)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        sid,
                        paper_id,
                        section_key,
                        sec["title"],
                        int(sec.get("level", 1)),
                        int(sec.get("page_start", 1)),
                        int(sec.get("page_end", sec.get("page_start", 1))),
                        sec["content"],
                        idx,
                    ),
                )
                out.append(
                    PaperSectionOut(
                        id=sid,
                        paper_id=paper_id,
                        section_key=section_key,
                        title=sec["title"],
                        level=int(sec.get("level", 1)),
                        page_start=int(sec.get("page_start", 1)),
                        page_end=int(sec.get("page_end", sec.get("page_start", 1))),
                        content=sec["content"],
                        order_index=idx,
                    )
                )
            return out

    def list_sections(self, paper_id: str) -> list[PaperSectionOut]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM paper_sections WHERE paper_id = ? ORDER BY order_index ASC",
                (paper_id,),
            ).fetchall()
            return [
                PaperSectionOut(
                    id=r["id"],
                    paper_id=r["paper_id"],
                    section_key=r["section_key"],
                    title=r["title"],
                    level=int(r["level"]),
                    page_start=int(r["page_start"]),
                    page_end=int(r["page_end"]),
                    content=r["content"],
                    order_index=int(r["order_index"]),
                )
                for r in rows
            ]

    def get_section(self, paper_id: str, section_key: str) -> PaperSectionOut | None:
        with self.db.connection() as conn:
            r = conn.execute(
                "SELECT * FROM paper_sections WHERE paper_id = ? AND (section_key = ? OR id = ?)",
                (paper_id, section_key, section_key),
            ).fetchone()
            if not r:
                return None
            return PaperSectionOut(
                id=r["id"],
                paper_id=r["paper_id"],
                section_key=r["section_key"],
                title=r["title"],
                level=int(r["level"]),
                page_start=int(r["page_start"]),
                page_end=int(r["page_end"]),
                content=r["content"],
                order_index=int(r["order_index"]),
            )

    # ---------- Living Paper Blocks ----------
    def list_living_blocks(self, paper_id: str, language: str | None = None) -> list[LivingBlockOut]:
        with self.db.connection() as conn:
            if language:
                rows = conn.execute(
                    """
                    SELECT * FROM living_blocks
                    WHERE paper_id = ? AND (language = ? OR block_type IN ('user_note', 'pinned_qa', 'studio_artifact'))
                    ORDER BY order_index ASC, updated_at ASC
                    """,
                    (paper_id, language),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM living_blocks WHERE paper_id = ? ORDER BY order_index ASC, updated_at ASC",
                    (paper_id,),
                ).fetchall()
            return [
                LivingBlockOut(
                    id=r["id"],
                    paper_id=r["paper_id"],
                    section_id=r["section_id"] or "",
                    order_index=int(r["order_index"]),
                    block_type=r["block_type"],
                    language=r["language"] or "en",
                    content=_loads(r["content_json"], {}),
                    updated_at=str(r["updated_at"] or ""),
                )
                for r in rows
            ]

    def find_cached_block(
        self, paper_id: str, block_type: str, language: str, section_id: str = ""
    ) -> LivingBlockOut | None:
        with self.db.connection() as conn:
            r = conn.execute(
                """
                SELECT * FROM living_blocks
                WHERE paper_id = ? AND block_type = ? AND language = ? AND section_id = ?
                ORDER BY updated_at DESC LIMIT 1
                """,
                (paper_id, block_type, language, section_id),
            ).fetchone()
            if not r:
                return None
            return LivingBlockOut(
                id=r["id"],
                paper_id=r["paper_id"],
                section_id=r["section_id"] or "",
                order_index=int(r["order_index"]),
                block_type=r["block_type"],
                language=r["language"] or "en",
                content=_loads(r["content_json"], {}),
                updated_at=str(r["updated_at"] or ""),
            )

    def create_living_block(self, paper_id: str, data: LivingBlockCreate) -> LivingBlockOut:
        bid = str(uuid.uuid4())
        with self.db.connection() as conn:
            order_index = data.order_index
            if order_index is None:
                mx = conn.execute(
                    "SELECT COALESCE(MAX(order_index), -1) FROM living_blocks WHERE paper_id = ?",
                    (paper_id,),
                ).fetchone()[0]
                order_index = int(mx) + 1
            conn.execute(
                """
                INSERT INTO living_blocks (id, paper_id, section_id, order_index, block_type, language, content_json)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bid,
                    paper_id,
                    data.section_id,
                    order_index,
                    data.block_type,
                    data.language,
                    json.dumps(data.content),
                ),
            )
            r = conn.execute("SELECT * FROM living_blocks WHERE id = ?", (bid,)).fetchone()
            return LivingBlockOut(
                id=r["id"],
                paper_id=r["paper_id"],
                section_id=r["section_id"] or "",
                order_index=int(r["order_index"]),
                block_type=r["block_type"],
                language=r["language"] or "en",
                content=_loads(r["content_json"], {}),
                updated_at=str(r["updated_at"] or ""),
            )

    def upsert_cached_block(
        self,
        paper_id: str,
        block_type: str,
        language: str,
        content: dict[str, Any],
        section_id: str = "",
        order_index: int | None = None,
    ) -> LivingBlockOut:
        existing = self.find_cached_block(paper_id, block_type, language, section_id)
        if existing:
            updated = self.update_living_block(existing.id, LivingBlockUpdate(content=content))
            assert updated is not None
            return updated
        return self.create_living_block(
            paper_id,
            LivingBlockCreate(
                section_id=section_id,
                order_index=order_index,
                block_type=block_type,
                language=language,
                content=content,
            ),
        )

    def update_living_block(self, block_id: str, data: LivingBlockUpdate) -> LivingBlockOut | None:
        with self.db.connection() as conn:
            r = conn.execute("SELECT * FROM living_blocks WHERE id = ?", (block_id,)).fetchone()
            if not r:
                return None
            section_id = data.section_id if data.section_id is not None else r["section_id"]
            order_index = data.order_index if data.order_index is not None else int(r["order_index"])
            content_json = json.dumps(data.content) if data.content is not None else r["content_json"]
            conn.execute(
                """
                UPDATE living_blocks
                SET section_id = ?, order_index = ?, content_json = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (section_id, order_index, content_json, block_id),
            )
            r2 = conn.execute("SELECT * FROM living_blocks WHERE id = ?", (block_id,)).fetchone()
            return LivingBlockOut(
                id=r2["id"],
                paper_id=r2["paper_id"],
                section_id=r2["section_id"] or "",
                order_index=int(r2["order_index"]),
                block_type=r2["block_type"],
                language=r2["language"] or "en",
                content=_loads(r2["content_json"], {}),
                updated_at=str(r2["updated_at"] or ""),
            )

    def delete_blocks_by_type(self, paper_id: str, block_types: tuple[str, ...]) -> None:
        placeholders = ",".join("?" for _ in block_types)
        with self.db.connection() as conn:
            conn.execute(
                f"DELETE FROM living_blocks WHERE paper_id = ? AND block_type IN ({placeholders})",
                (paper_id, *block_types),
            )

    def delete_living_block(self, block_id: str) -> bool:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM living_blocks WHERE id = ?", (block_id,))
            conn.execute(
                "UPDATE studio_artifacts SET pinned_block_id = '' WHERE pinned_block_id = ?",
                (block_id,),
            )
            return cur.rowcount > 0

    # ---------- Studio Artifacts ----------
    @staticmethod
    def _row_to_artifact(r: Any) -> StudioArtifactOut:
        return StudioArtifactOut(
            id=r["id"],
            paper_id=r["paper_id"],
            project_id=r["project_id"],
            group_id=r["group_id"] or "",
            kind=r["kind"],
            title=r["title"],
            prompt=r["prompt"] or "",
            scope_type=r["scope_type"] or "paper",
            scope_ref=r["scope_ref"] or "",
            language=r["language"] or "en",
            current_version=int(r["current_version"]),
            versions=[StudioArtifactVersion(**v) for v in _loads(r["versions_json"], [])],
            pinned_block_id=r["pinned_block_id"] or "",
            created_at=str(r["created_at"] or ""),
            updated_at=str(r["updated_at"] or ""),
        )

    @staticmethod
    def _version(number: int, instruction: str, data: dict[str, Any]) -> dict[str, Any]:
        return {
            "version": number,
            "instruction": instruction,
            "data": data,
            "created_at": datetime.now(UTC).strftime("%Y-%m-%d %H:%M:%S"),
        }

    def list_paper_artifacts(self, paper_id: str) -> list[StudioArtifactOut]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM studio_artifacts WHERE paper_id = ? ORDER BY updated_at DESC, rowid DESC",
                (paper_id,),
            ).fetchall()
            return [self._row_to_artifact(r) for r in rows]

    def list_project_artifacts(
        self, project_id: str, group_id: str | None = None
    ) -> list[StudioArtifactOut]:
        """Multi-paper artifacts only; single-paper ones are listed with their paper."""
        query = "SELECT * FROM studio_artifacts WHERE project_id = ? AND paper_id IS NULL"
        params: list[Any] = [project_id]
        if group_id:
            query += " AND group_id = ?"
            params.append(group_id)
        with self.db.connection() as conn:
            rows = conn.execute(query + " ORDER BY updated_at DESC, rowid DESC", params).fetchall()
            return [self._row_to_artifact(r) for r in rows]

    def get_artifact(self, artifact_id: str) -> StudioArtifactOut | None:
        with self.db.connection() as conn:
            r = conn.execute("SELECT * FROM studio_artifacts WHERE id = ?", (artifact_id,)).fetchone()
            return self._row_to_artifact(r) if r else None

    def create_artifact(
        self,
        *,
        kind: str,
        title: str,
        data: dict[str, Any],
        paper_id: str | None = None,
        project_id: str | None = None,
        group_id: str = "",
        prompt: str = "",
        scope_type: str = "paper",
        scope_ref: str = "",
        language: str = "en",
        instruction: str = "",
    ) -> StudioArtifactOut:
        aid = str(uuid.uuid4())
        versions = [self._version(1, instruction or prompt, data)]
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO studio_artifacts (
                    id, paper_id, project_id, group_id, kind, title, prompt,
                    scope_type, scope_ref, language, current_version, versions_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)
                """,
                (
                    aid,
                    paper_id,
                    project_id,
                    group_id,
                    kind,
                    title,
                    prompt,
                    scope_type,
                    scope_ref,
                    language,
                    json.dumps(versions),
                ),
            )
        artifact = self.get_artifact(aid)
        assert artifact is not None
        return artifact

    def append_artifact_version(
        self,
        artifact_id: str,
        instruction: str,
        data: dict[str, Any],
        title: str | None = None,
    ) -> StudioArtifactOut | None:
        """Adds a version and makes it current. Earlier versions are never overwritten."""
        # One connection (and the database lock) so concurrent refinements cannot drop a version.
        with self.db.connection() as conn:
            r = conn.execute("SELECT * FROM studio_artifacts WHERE id = ?", (artifact_id,)).fetchone()
            if not r:
                return None
            versions = _loads(r["versions_json"], [])
            number = max((v["version"] for v in versions), default=0) + 1
            versions.append(self._version(number, instruction, data))
            conn.execute(
                """
                UPDATE studio_artifacts
                SET versions_json = ?, current_version = ?, title = ?, updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
                """,
                (json.dumps(versions), number, title or r["title"], artifact_id),
            )
        return self.get_artifact(artifact_id)

    def update_artifact(
        self,
        artifact_id: str,
        *,
        title: str | None = None,
        current_version: int | None = None,
        pinned_block_id: str | None = None,
    ) -> StudioArtifactOut | None:
        updates = {
            key: value
            for key, value in (
                ("title", title),
                ("current_version", current_version),
                ("pinned_block_id", pinned_block_id),
            )
            if value is not None
        }
        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            with self.db.connection() as conn:
                conn.execute(
                    f"UPDATE studio_artifacts SET {set_clause}, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                    [*updates.values(), artifact_id],
                )
        return self.get_artifact(artifact_id)

    def delete_artifact(self, artifact_id: str) -> bool:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM studio_artifacts WHERE id = ?", (artifact_id,))
            return cur.rowcount > 0

    # ---------- Highlights ----------
    def list_highlights(self, paper_id: str) -> list[HighlightOut]:
        with self.db.connection() as conn:
            rows = conn.execute(
                "SELECT * FROM highlights WHERE paper_id = ? ORDER BY page_number ASC, created_at ASC",
                (paper_id,),
            ).fetchall()
            return [
                HighlightOut(
                    id=r["id"],
                    paper_id=r["paper_id"],
                    page_number=int(r["page_number"]),
                    color=r["color"],
                    text=r["text"],
                    note=r["note"] or "",
                    rects=_loads(r["rects_json"], []),
                    category=r["category"] or "user",
                    created_at=str(r["created_at"] or ""),
                )
                for r in rows
            ]

    def create_highlight(self, paper_id: str, data: HighlightCreate) -> HighlightOut:
        hid = str(uuid.uuid4())
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO highlights (id, paper_id, page_number, color, text, note, rects_json, category)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    hid,
                    paper_id,
                    data.page_number,
                    data.color,
                    data.text,
                    data.note,
                    json.dumps(data.rects),
                    data.category,
                ),
            )
            r = conn.execute("SELECT * FROM highlights WHERE id = ?", (hid,)).fetchone()
            return HighlightOut(
                id=r["id"],
                paper_id=r["paper_id"],
                page_number=int(r["page_number"]),
                color=r["color"],
                text=r["text"],
                note=r["note"] or "",
                rects=_loads(r["rects_json"], []),
                category=r["category"] or "user",
                created_at=str(r["created_at"] or ""),
            )

    def update_highlight(self, highlight_id: str, data: HighlightUpdate) -> HighlightOut | None:
        with self.db.connection() as conn:
            r = conn.execute("SELECT * FROM highlights WHERE id = ?", (highlight_id,)).fetchone()
            if not r:
                return None
            color = data.color if data.color is not None else r["color"]
            note = data.note if data.note is not None else r["note"]
            conn.execute("UPDATE highlights SET color = ?, note = ? WHERE id = ?", (color, note, highlight_id))
            r2 = conn.execute("SELECT * FROM highlights WHERE id = ?", (highlight_id,)).fetchone()
            return HighlightOut(
                id=r2["id"],
                paper_id=r2["paper_id"],
                page_number=int(r2["page_number"]),
                color=r2["color"],
                text=r2["text"],
                note=r2["note"] or "",
                rects=_loads(r2["rects_json"], []),
                category=r2["category"] or "user",
                created_at=str(r2["created_at"] or ""),
            )

    def delete_highlight(self, highlight_id: str) -> bool:
        with self.db.connection() as conn:
            cur = conn.execute("DELETE FROM highlights WHERE id = ?", (highlight_id,))
            return cur.rowcount > 0

    # ---------- Chat Messages ----------
    def list_chat_messages(self, paper_id: str | None = None, scope_ref: str | None = None) -> list[ChatMessageOut]:
        with self.db.connection() as conn:
            if paper_id:
                rows = conn.execute(
                    "SELECT * FROM chat_messages WHERE paper_id = ? ORDER BY created_at ASC, rowid ASC",
                    (paper_id,),
                ).fetchall()
            elif scope_ref:
                rows = conn.execute(
                    "SELECT * FROM chat_messages WHERE scope_ref = ? ORDER BY created_at ASC",
                    (scope_ref,),
                ).fetchall()
            else:
                rows = conn.execute("SELECT * FROM chat_messages ORDER BY created_at DESC LIMIT 50").fetchall()
            return [
                ChatMessageOut(
                    id=r["id"],
                    paper_id=r["paper_id"],
                    project_id=r["project_id"],
                    scope=r["scope"],
                    scope_ref=r["scope_ref"] or "",
                    role=r["role"],
                    content=r["content"],
                    citations=[CitationChip(**c) for c in _loads(r["citations_json"], [])],
                    visual=_loads(r["visual_json"], None),
                    created_at=str(r["created_at"] or ""),
                )
                for r in rows
            ]

    def add_chat_message(
        self,
        *,
        paper_id: str | None,
        project_id: str | None,
        scope: str,
        scope_ref: str,
        role: str,
        content: str,
        citations: list[CitationChip] | None = None,
        visual: dict[str, Any] | None = None,
    ) -> ChatMessageOut:
        mid = str(uuid.uuid4())
        cit_list = [c.model_dump() for c in (citations or [])]
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO chat_messages (id, paper_id, project_id, scope, scope_ref, role, content, citations_json, visual_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    mid,
                    paper_id,
                    project_id,
                    scope,
                    scope_ref,
                    role,
                    content,
                    json.dumps(cit_list),
                    json.dumps(visual),
                ),
            )
            r = conn.execute("SELECT * FROM chat_messages WHERE id = ?", (mid,)).fetchone()
            return ChatMessageOut(
                id=r["id"],
                paper_id=r["paper_id"],
                project_id=r["project_id"],
                scope=r["scope"],
                scope_ref=r["scope_ref"] or "",
                role=r["role"],
                content=r["content"],
                citations=[CitationChip(**c) for c in _loads(r["citations_json"], [])],
                visual=_loads(r["visual_json"], None),
                created_at=str(r["created_at"] or ""),
            )

    def last_chat_message(
        self, *, paper_id: str | None, project_id: str | None, scope: str, scope_ref: str
    ) -> ChatMessageOut | None:
        with self.db.connection() as conn:
            r = conn.execute(
                """
                SELECT * FROM chat_messages
                WHERE paper_id IS ? AND project_id IS ? AND scope = ? AND scope_ref = ?
                ORDER BY created_at DESC, rowid DESC LIMIT 1
                """,
                (paper_id, project_id, scope, scope_ref),
            ).fetchone()
            return self._row_to_message(r) if r else None

    def update_chat_message(
        self, message_id: str, *, content: str, citations: list[CitationChip]
    ) -> ChatMessageOut:
        with self.db.connection() as conn:
            conn.execute(
                "UPDATE chat_messages SET content = ?, citations_json = ? WHERE id = ?",
                (content, json.dumps([c.model_dump() for c in citations]), message_id),
            )
            r = conn.execute("SELECT * FROM chat_messages WHERE id = ?", (message_id,)).fetchone()
            return self._row_to_message(r)

    @staticmethod
    def _row_to_message(r: Any) -> ChatMessageOut:
        return ChatMessageOut(
            id=r["id"],
            paper_id=r["paper_id"],
            project_id=r["project_id"],
            scope=r["scope"],
            scope_ref=r["scope_ref"] or "",
            role=r["role"],
            content=r["content"],
            citations=[CitationChip(**c) for c in _loads(r["citations_json"], [])],
            visual=_loads(r["visual_json"], None),
            created_at=str(r["created_at"] or ""),
        )

    def clear_chat_messages(self, paper_id: str) -> None:
        with self.db.connection() as conn:
            conn.execute("DELETE FROM chat_messages WHERE paper_id = ?", (paper_id,))

    # ---------- Settings ----------
    @staticmethod
    def _merge_academic_search(raw: Any) -> dict[str, Any]:
        defaults = DEFAULT_SETTINGS["academic_search"]
        current = raw if isinstance(raw, dict) else {}
        merged: dict[str, Any] = {}
        for key, default_val in defaults.items():
            if isinstance(default_val, dict):
                saved_val = current.get(key)
                merged[key] = {
                    **default_val,
                    **(saved_val if isinstance(saved_val, dict) else {}),
                }
            else:
                merged[key] = current[key] if key in current else default_val
        for key, val in current.items():
            if key not in merged:
                merged[key] = val
        return merged

    def get_all_settings(self) -> dict[str, Any]:
        with self.db.connection() as conn:
            rows = conn.execute("SELECT key, value_json FROM app_settings").fetchall()
            out = {r["key"]: _loads(r["value_json"], None) for r in rows}
        out["academic_search"] = self._merge_academic_search(out.get("academic_search"))
        return out

    def update_settings(self, patch: dict[str, Any]) -> dict[str, Any]:
        with self.db.connection() as conn:
            for key, val in patch.items():
                conn.execute(
                    """
                    INSERT INTO app_settings (key, value_json, updated_at)
                    VALUES (?, ?, CURRENT_TIMESTAMP)
                    ON CONFLICT(key) DO UPDATE SET value_json = excluded.value_json, updated_at = CURRENT_TIMESTAMP
                    """,
                    (key, json.dumps(val)),
                )
        return self.get_all_settings()

    # ---------- LLM usage ledger ----------
    def record_llm_usage(
        self,
        *,
        operation: str,
        provider: str,
        model: str,
        paper_id: str = "",
        profile: str = "balanced",
        input_tokens: int = 0,
        output_tokens: int = 0,
        cache_creation_tokens: int = 0,
        cache_read_tokens: int = 0,
        estimated_cost_usd: float = 0.0,
    ) -> str:
        usage_id = str(uuid.uuid4())
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO llm_usage (
                    id, paper_id, operation, provider, model, profile, input_tokens,
                    output_tokens, cache_creation_tokens, cache_read_tokens, estimated_cost_usd
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    usage_id,
                    paper_id,
                    operation,
                    provider,
                    model,
                    profile,
                    input_tokens,
                    output_tokens,
                    cache_creation_tokens,
                    cache_read_tokens,
                    estimated_cost_usd,
                ),
            )
        return usage_id

    # ---------- Provider rate limits ----------
    def upsert_provider_rate_limits(
        self, provider: str, model: str, limits: dict[str, Any]
    ) -> None:
        with self.db.connection() as conn:
            conn.execute(
                """
                INSERT INTO provider_rate_limits (provider, model, limits_json, updated_at)
                VALUES (?, ?, ?, CURRENT_TIMESTAMP)
                ON CONFLICT(provider) DO UPDATE SET model = excluded.model,
                    limits_json = excluded.limits_json, updated_at = CURRENT_TIMESTAMP
                """,
                (provider, model, json.dumps(limits)),
            )

    def list_provider_rate_limits(self) -> dict[str, dict[str, Any]]:
        with self.db.connection() as conn:
            rows = conn.execute("SELECT * FROM provider_rate_limits ORDER BY provider").fetchall()
        return {
            r["provider"]: {
                **_loads(r["limits_json"], {}),
                "model": r["model"] or "",
                "updated_at": str(r["updated_at"] or ""),
            }
            for r in rows
        }

    def get_usage_summary(
        self, paper_id: str | None = None, days: int = 30, hours: int | None = None
    ) -> dict[str, Any]:
        """``hours`` narrows the selected window; the rolling windows are always reported."""
        where = "WHERE created_at >= datetime('now', ?)"
        params: list[Any] = [f"-{int(hours)} hours" if hours else f"-{int(days)} days"]
        paper_filter = ""
        paper_params: list[Any] = []
        if paper_id:
            paper_filter = " AND paper_id = ?"
            paper_params = [paper_id]
            where += paper_filter
            params += paper_params
        sums = """
            COUNT(*) AS calls,
            COALESCE(SUM(input_tokens), 0) AS input_tokens,
            COALESCE(SUM(output_tokens), 0) AS output_tokens,
            COALESCE(SUM(cache_creation_tokens), 0) AS cache_creation_tokens,
            COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
            ROUND(COALESCE(SUM(estimated_cost_usd), 0.0), 6) AS estimated_cost_usd
        """
        window_columns: list[str] = []
        window_params: list[str] = []
        for name, modifier in _USAGE_WINDOWS:
            inside = "CASE WHEN created_at >= datetime('now', ?) THEN"
            window_columns += [
                f"SUM({inside} 1 ELSE 0 END) AS {name}_calls",
                f"SUM({inside} input_tokens + output_tokens + cache_creation_tokens "
                f"+ cache_read_tokens ELSE 0 END) AS {name}_tokens",
                f"SUM({inside} estimated_cost_usd ELSE 0 END) AS {name}_cost",
            ]
            window_params += [modifier] * 3

        with self.db.connection() as conn:
            totals = dict(conn.execute(f"SELECT {sums} FROM llm_usage {where}", params).fetchone())
            operations = conn.execute(
                f"SELECT operation, {sums} FROM llm_usage {where} GROUP BY operation "
                "ORDER BY estimated_cost_usd DESC, calls DESC",
                params,
            ).fetchall()
            models = conn.execute(
                f"SELECT provider, model, {sums} FROM llm_usage {where} GROUP BY provider, model "
                "ORDER BY estimated_cost_usd DESC, calls DESC",
                params,
            ).fetchall()
            recent = conn.execute(
                f"SELECT * FROM llm_usage {where} ORDER BY created_at DESC, rowid DESC LIMIT 50",
                params,
            ).fetchall()
            selected = {
                r["provider"]: r
                for r in conn.execute(
                    f"SELECT provider, {sums} FROM llm_usage {where} GROUP BY provider", params
                )
            }
            windows = {
                r["provider"]: r
                for r in conn.execute(
                    f"SELECT provider, {', '.join(window_columns)} FROM llm_usage "
                    f"WHERE created_at >= datetime('now', '-30 days'){paper_filter} "
                    "GROUP BY provider",
                    window_params + paper_params,
                )
            }
            month_cost = conn.execute(
                "SELECT COALESCE(SUM(estimated_cost_usd), 0.0) FROM llm_usage "
                "WHERE created_at >= datetime('now', '-30 days')"
            ).fetchone()[0]
            budget_row = conn.execute(
                "SELECT value_json FROM app_settings WHERE key = 'monthly_budget_usd'"
            ).fetchone()

        rate_limits = self.list_provider_rate_limits()
        try:
            budget = float(_loads(budget_row["value_json"], 0.0) if budget_row else 0.0)
        except (TypeError, ValueError):
            budget = 0.0

        prompt_tokens = (
            totals["input_tokens"] + totals["cache_creation_tokens"] + totals["cache_read_tokens"]
        )
        totals["cache_hit_rate"] = round(totals["cache_read_tokens"] / max(1, prompt_tokens), 4)

        def pick(row: Any, *keys: str) -> dict[str, Any]:
            return {k: row[k] for k in keys}

        def provider_entry(provider: str) -> dict[str, Any]:
            row = selected.get(provider)
            rolling = windows.get(provider)
            return {
                "provider": provider,
                **{key: row[key] if row else 0 for key in _PROVIDER_SUMS},
                "windows": {
                    name: {
                        "calls": rolling[f"{name}_calls"] if rolling else 0,
                        "tokens": rolling[f"{name}_tokens"] if rolling else 0,
                        "estimated_cost_usd": round(rolling[f"{name}_cost"], 6) if rolling else 0.0,
                    }
                    for name, _ in _USAGE_WINDOWS
                },
                "rate_limits": rate_limits.get(provider),
            }

        by_provider = [provider_entry(p) for p in {*selected, *windows, *rate_limits}]
        by_provider.sort(key=lambda e: (-e["estimated_cost_usd"], -e["calls"], e["provider"]))

        tokens = ("calls", "input_tokens", "output_tokens")
        return {
            "totals": totals,
            "by_operation": [
                pick(r, "operation", *tokens, "cache_read_tokens", "estimated_cost_usd")
                for r in operations
            ],
            "by_model": [
                pick(r, "provider", "model", *tokens, "estimated_cost_usd") for r in models
            ],
            "recent": [{**dict(r), "created_at": str(r["created_at"] or "")} for r in recent],
            "by_provider": by_provider,
            "rate_limits": rate_limits,
            "month_cost_usd": round(month_cost, 6),
            "monthly_budget_usd": budget,
        }

    def clear_usage(self) -> int:
        with self.db.connection() as conn:
            return conn.execute("DELETE FROM llm_usage").rowcount

    # ---------- Discover Cache ----------
    def get_discover_cache(self, cache_key: str) -> dict[str, Any] | None:
        with self.db.connection() as conn:
            row = conn.execute(
                """
                SELECT payload_json, (expires_at > datetime('now')) AS is_fresh
                FROM discover_cache
                WHERE cache_key = ?
                """,
                (cache_key,),
            ).fetchone()
            if not row:
                return None
            if not row["is_fresh"]:
                conn.execute("DELETE FROM discover_cache WHERE cache_key = ?", (cache_key,))
                return None
            parsed = _loads(row["payload_json"], None)
            return parsed if isinstance(parsed, dict) else None

    def set_discover_cache(
        self, cache_key: str, kind: str, payload: dict[str, Any], ttl_seconds: int
    ) -> None:
        ttl = max(1, int(ttl_seconds))
        with self.db.connection() as conn:
            conn.execute("DELETE FROM discover_cache WHERE expires_at <= datetime('now')")
            conn.execute(
                """
                INSERT INTO discover_cache (cache_key, kind, payload_json, created_at, expires_at)
                VALUES (?, ?, ?, datetime('now'), datetime('now', '+' || ? || ' seconds'))
                ON CONFLICT(cache_key) DO UPDATE SET
                    kind = excluded.kind,
                    payload_json = excluded.payload_json,
                    created_at = datetime('now'),
                    expires_at = excluded.expires_at
                """,
                (cache_key, kind, json.dumps(payload, ensure_ascii=False), str(ttl)),
            )

    def clear_discover_cache(self) -> int:
        with self.db.connection() as conn:
            return conn.execute("DELETE FROM discover_cache").rowcount
