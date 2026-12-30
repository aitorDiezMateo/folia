"""Warns when a paper in the library is retracted, corrected or has a newer version.

For a new version, Folia compares the user's highlights with the new PDF and says which quotes are
no longer in it.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import tempfile
import uuid
from pathlib import Path
from typing import Any

import httpx

from backend.db.database import Database
from backend.db.models import PaperOut
from backend.db.repositories import Repository
from backend.discover.clients import polite_headers
from backend.discover.merger import normalize_arxiv_id, normalize_doi
from backend.discover.service import _academic_cfg
from backend.ingestion.metadata import download_pdf
from backend.ingestion.pages import PageIndex
from backend.ingestion.parser import read_page_texts

logger = logging.getLogger(__name__)

SERIOUS = ("retraction", "partial_retraction", "withdrawal", "removal", "expression_of_concern")
_CORRECTIONS = ("correction", "corrigendum", "erratum")
_RECHECK_DAYS = 7
_BATCH = 25
_USER_BLOCKS = ("pinned_qa", "user_note")
_ARXIV_ENTRY_RE = re.compile(
    r"<entry>.*?<id>https?://arxiv\.org/abs/([^<]+?)v(\d+)</id>.*?</entry>", re.DOTALL
)
_WITHDRAWN_RE = re.compile(r"this (?:paper|article|submission|manuscript) (?:has been|is|was) withdrawn", re.I)


# ---------- Stored alerts ----------
def _row(r: Any) -> dict[str, Any]:
    return {
        "id": r["id"],
        "paper_id": r["paper_id"],
        "paper_title": r["title"],
        "project_id": r["project_id"],
        "kind": r["kind"],
        "serious": r["kind"] in SERIOUS,
        "ref": r["ref"],
        **json.loads(r["detail_json"] or "{}"),
        "created_at": str(r["created_at"] or ""),
        "dismissed": bool(r["dismissed_at"]),
    }


def list_alerts(
    repo: Repository,
    *,
    project_id: str | None = None,
    paper_id: str | None = None,
    include_dismissed: bool = False,
) -> list[dict[str, Any]]:
    where, params = ["1 = 1"], []
    if project_id:
        where.append("p.project_id = ?")
        params.append(project_id)
    if paper_id:
        where.append("a.paper_id = ?")
        params.append(paper_id)
    if not include_dismissed:
        where.append("a.dismissed_at IS NULL")
    with repo.db.connection() as conn:
        rows = conn.execute(
            f"""
            SELECT a.*, p.title, p.project_id FROM paper_alerts a JOIN papers p ON p.id = a.paper_id
            WHERE {' AND '.join(where)} ORDER BY a.created_at DESC, a.rowid DESC
            """,
            params,
        ).fetchall()
    alerts = [_row(r) for r in rows]
    return sorted(alerts, key=lambda a: not a["serious"])


def serious_alerts(repo: Repository, paper_ids: set[str]) -> dict[str, str]:
    """A one-line warning for each paper that should not be cited without thinking.

    Dismissing hides an alert from the user's list; the paper is still retracted.
    """
    return {
        a["paper_id"]: f"{a['kind'].replace('_', ' ')} notice: {a.get('url') or a['ref']}"
        for a in list_alerts(repo, include_dismissed=True)
        if a["serious"] and a["paper_id"] in paper_ids
    }


def dismiss_alert(repo: Repository, alert_id: str) -> bool:
    with repo.db.connection() as conn:
        cur = conn.execute(
            "UPDATE paper_alerts SET dismissed_at = CURRENT_TIMESTAMP WHERE id = ?", (alert_id,)
        )
        return cur.rowcount > 0


def _known(repo: Repository, paper_id: str, kind: str, ref: str) -> bool:
    with repo.db.connection() as conn:
        return (
            conn.execute(
                "SELECT 1 FROM paper_alerts WHERE paper_id = ? AND kind = ? AND ref = ?",
                (paper_id, kind, ref),
            ).fetchone()
            is not None
        )


def _store(repo: Repository, paper_id: str, kind: str, ref: str, detail: dict[str, Any]) -> None:
    with repo.db.connection() as conn:
        conn.execute(
            "INSERT OR IGNORE INTO paper_alerts (id, paper_id, kind, ref, detail_json) VALUES (?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), paper_id, kind, ref, json.dumps(detail, ensure_ascii=False)),
        )
        if kind == "new_version":  # the latest version replaces the older notice
            conn.execute(
                "DELETE FROM paper_alerts WHERE paper_id = ? AND kind = ? AND ref != ?",
                (paper_id, kind, ref),
            )


# ---------- What a change touches ----------
def user_notes(repo: Repository, paper_id: str) -> list[dict[str, Any]]:
    """Everything the user or an agent wrote on a paper that leans on its text."""
    notes: list[dict[str, Any]] = [
        {
            "type": "highlight",
            "id": h.id,
            "page": h.page_number,
            "quote": h.text[:400],
            "note": h.note[:200],
        }
        for h in repo.list_highlights(paper_id)
        if h.text.strip()
    ]
    for block in repo.list_living_blocks(paper_id):
        if block.block_type not in _USER_BLOCKS:
            continue
        title = str(block.content.get("question") or block.content.get("title") or "")
        notes.append({"type": "note", "id": block.id, "page": None, "quote": "", "note": title[:200]})
    with repo.db.connection() as conn:
        cells = conn.execute(
            """
            SELECT c.quote, c.page_number, c.value, t.title, t.id FROM extraction_cells c
            JOIN extraction_tables t ON t.id = c.table_id WHERE c.paper_id = ? AND c.quote != ''
            """,
            (paper_id,),
        ).fetchall()
    notes += [
        {
            "type": "table_cell",
            "id": c["id"],
            "page": c["page_number"],
            "quote": c["quote"][:400],
            "note": f"{c['title']}: {c['value']}"[:200],
        }
        for c in cells
    ]
    return notes


def local_arxiv_version(repo: Repository, paper_id: str, arxiv_id: str) -> int:
    """The version printed in the margin of the first page, or 0."""
    pages = repo.list_pages(paper_id)[:2]
    pattern = re.compile(re.escape(arxiv_id) + r"\s*v(\d{1,3})\b", re.IGNORECASE)
    for _, text in pages:
        if match := pattern.search(text):
            return int(match.group(1))
    return 0


async def _quotes_missing_from(
    repo: Repository, paper_id: str, arxiv_id: str, version: int
) -> list[dict[str, Any]] | None:
    """Notes whose quote the new version no longer prints; None when it could not be compared."""
    notes = [n for n in user_notes(repo, paper_id) if n["quote"]]
    if not notes:
        return []
    old = PageIndex(repo.list_pages(paper_id))
    with tempfile.TemporaryDirectory() as folder:
        target = Path(folder) / "new.pdf"
        if not await download_pdf(f"https://arxiv.org/pdf/{arxiv_id}v{version}", target):
            return None
        pages = await asyncio.to_thread(read_page_texts, target)
    new = PageIndex(pages)
    if not new:
        return None
    changed = []
    for note in notes:
        match = new.find_quote(note["quote"])
        if match is None:
            # A quote that the old text does not contain either is a figure crop or a formula.
            if old and old.find_quote(note["quote"]):
                changed.append({**note, "change": "gone"})
        elif note["page"] and match.page_number != note["page"]:
            changed.append({**note, "change": "moved", "new_page": match.page_number})
    return changed


# ---------- Checking ----------
async def _crossref_notices(client: httpx.AsyncClient, doi: str, email: str) -> list[dict[str, Any]]:
    resp = await client.get(f"https://api.crossref.org/works/{doi}", headers=polite_headers(email))
    if resp.status_code != 200:
        return []
    return [u for u in (resp.json().get("message") or {}).get("updated-by") or [] if isinstance(u, dict)]


async def _arxiv_state(client: httpx.AsyncClient, ids: list[str]) -> dict[str, tuple[int, bool]]:
    """Latest version of each paper, and whether its authors withdrew it."""
    if not ids:
        return {}
    resp = await client.get(
        "https://export.arxiv.org/api/query",
        params={"id_list": ",".join(ids), "max_results": len(ids)},
        headers=polite_headers(),
    )
    if resp.status_code != 200:
        return {}
    return {
        normalize_arxiv_id(m.group(1)): (int(m.group(2)), bool(_WITHDRAWN_RE.search(m.group(0))))
        for m in _ARXIV_ENTRY_RE.finditer(resp.text)
    }


async def check_papers(repo: Repository, papers: list[PaperOut]) -> int:
    """Asks Crossref and arXiv about these papers and stores what is new. Returns how many alerts."""
    email = _academic_cfg(repo)["crossref_email"]
    created = 0
    async with httpx.AsyncClient(timeout=20.0, follow_redirects=True) as client:
        arxiv_ids = {p.id: normalize_arxiv_id(p.arxiv_id) for p in papers if normalize_arxiv_id(p.arxiv_id)}
        try:
            versions = await _arxiv_state(client, sorted(set(arxiv_ids.values())))
        except httpx.HTTPError:
            versions = {}
        for paper in papers:
            answered = paper.id not in arxiv_ids or arxiv_ids[paper.id] in versions
            doi = normalize_doi(paper.doi)
            if doi and "10.48550/arxiv" not in doi.lower():
                try:
                    notices = await _crossref_notices(client, doi, email)
                except httpx.HTTPError:
                    notices, answered = [], False
                for notice in notices:
                    kind = str(notice.get("type") or "").lower().replace("-", "_")
                    kind = "correction" if kind in _CORRECTIONS else kind
                    ref = str(notice.get("DOI") or "")
                    if kind not in (*SERIOUS, "correction") or _known(repo, paper.id, kind, ref):
                        continue
                    parts = ((notice.get("updated") or {}).get("date-parts") or [[]])[0]
                    notes = user_notes(repo, paper.id)
                    _store(
                        repo,
                        paper.id,
                        kind,
                        ref,
                        {
                            "url": f"https://doi.org/{ref}" if ref else "",
                            "date": "-".join(f"{int(p):02d}" for p in parts),
                            "affected": notes[:50],
                            "affected_total": len(notes),
                        },
                    )
                    created += 1
                await asyncio.sleep(0.25)
            if arxiv_id := arxiv_ids.get(paper.id):
                created += await _check_arxiv(repo, paper, arxiv_id, versions.get(arxiv_id))
            if answered:
                with repo.db.connection() as conn:
                    conn.execute("UPDATE papers SET checked_at = CURRENT_TIMESTAMP WHERE id = ?", (paper.id,))
    return created


async def _check_arxiv(
    repo: Repository, paper: PaperOut, arxiv_id: str, state: tuple[int, bool] | None
) -> int:
    if state is None:
        return 0
    latest, withdrawn = state
    url = f"https://arxiv.org/abs/{arxiv_id}v{latest}"
    if withdrawn:
        if _known(repo, paper.id, "withdrawal", arxiv_id):
            return 0
        notes = user_notes(repo, paper.id)
        _store(
            repo, paper.id, "withdrawal", arxiv_id,
            {"url": url, "affected": notes[:50], "affected_total": len(notes)},
        )
        return 1
    have = local_arxiv_version(repo, paper.id, arxiv_id)
    if not have or latest <= have or _known(repo, paper.id, "new_version", f"v{latest}"):
        return 0
    changed = await _quotes_missing_from(repo, paper.id, arxiv_id, latest)
    _store(
        repo, paper.id, "new_version", f"v{latest}",
        {
            "url": url,
            "have_version": have,
            "latest_version": latest,
            "compared": changed is not None,
            "affected": (changed or [])[:50],
            "affected_total": len(changed or []),
        },
    )
    return 1


def papers_to_check(repo: Repository, limit: int = _BATCH) -> list[PaperOut]:
    with repo.db.connection() as conn:
        rows = conn.execute(
            f"""
            SELECT id FROM papers
            WHERE (doi != '' OR arxiv_id != '')
              AND (checked_at IS NULL OR checked_at < datetime('now', '-{_RECHECK_DAYS} days'))
            ORDER BY checked_at IS NOT NULL, checked_at LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [p for r in rows if (p := repo.get_paper(r["id"]))]


async def alert_loop(db: Database, poll_seconds: int = 3600) -> None:
    """Checks a few papers an hour, each one weekly, unless the user turned it off."""
    if os.environ.get("PYTEST_CURRENT_TEST"):
        return
    await asyncio.sleep(90)  # opening the app comes first
    while True:
        try:
            repo = Repository(db)
            if repo.get_all_settings().get("check_paper_updates", True):
                if papers := papers_to_check(repo):
                    await check_papers(repo, papers)
        except Exception:
            logger.exception("Checking papers for retractions and new versions failed")
        await asyncio.sleep(poll_seconds)
