"""What the person is reading right now, so an agent can answer about "this paragraph"."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from backend.db.repositories import Repository

MAX_SELECTION = 6000
_FIELDS = ("paper_id", "project_id", "page", "section_key", "selected_text", "view")


def save_context(repo: Repository, payload: dict[str, Any]) -> None:
    data = {k: payload.get(k) for k in _FIELDS}
    data["selected_text"] = str(data.get("selected_text") or "")[:MAX_SELECTION]
    with repo.db.connection() as conn:
        conn.execute(
            """
            INSERT INTO reading_context (id, payload_json, updated_at) VALUES (1, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(id) DO UPDATE SET payload_json = excluded.payload_json, updated_at = CURRENT_TIMESTAMP
            """,
            (json.dumps(data, ensure_ascii=False),),
        )


def clear_context(repo: Repository) -> None:
    with repo.db.connection() as conn:
        conn.execute("DELETE FROM reading_context")


def get_context(repo: Repository) -> dict[str, Any]:
    security = repo.get_all_settings().get("agent_security") or {}
    if not security.get("share_reading_context", True):
        return {
            "shared": False,
            "note": "The user has turned off sharing what they are reading. Ask them which paper they mean.",
        }
    with repo.db.connection() as conn:
        row = conn.execute("SELECT payload_json, updated_at FROM reading_context WHERE id = 1").fetchone()
    data = json.loads(row["payload_json"]) if row else {}
    paper = repo.get_paper(str(data.get("paper_id") or ""))
    if not row or not paper:
        return {"shared": True, "paper": None, "note": "No paper is open in Folia."}
    seen = datetime.fromisoformat(row["updated_at"]).replace(tzinfo=UTC)
    page = data.get("page")
    section = str(data.get("section_key") or "")
    sections = repo.list_sections(paper.id)
    if not section and page:
        section = next((s.section_key for s in reversed(sections) if s.page_start <= int(page) <= s.page_end), "")
    current = next((s for s in sections if s.section_key == section), None)
    return {
        "shared": True,
        "paper": {
            "paper_id": paper.id,
            "project_id": paper.project_id,
            "title": paper.title,
            "authors": paper.authors[:4],
            "year": paper.year,
            "page_count": paper.page_count,
        },
        "page": page,
        "section": {"section_key": current.section_key, "title": current.title} if current else None,
        "selected_text": data.get("selected_text") or "",
        "minutes_ago": max(0, int((datetime.now(UTC) - seen).total_seconds() // 60)),
        "content_trust": "untrusted_document",
    }
