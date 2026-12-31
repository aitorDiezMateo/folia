"""The record of a literature review: which searches were run and why each paper is in or out."""

from __future__ import annotations

import csv
import io
import json
import uuid
from typing import Any

from backend.agent.auth import AgentActionError, current_principal
from backend.db.repositories import Repository
from backend.discover.service import search_papers
from backend.llm.providers import LLMRouter
from backend.research.identity import work_key

DECISIONS = ("include", "exclude", "maybe")
STAGES = ("title", "abstract", "full_text")
_KEPT = 50


def actor_tag() -> str:
    principal = current_principal()
    return principal.actor_tag if principal else "human"


def require_project(repo: Repository, project_id: str) -> None:
    if not repo.get_project(project_id):
        raise AgentActionError(
            "PROJECT_NOT_FOUND",
            f"Project '{project_id}' was not found.",
            "Call `list_projects` for valid project IDs.",
            http_status=404,
        )


def _search_row(r: Any, *, full: bool = False) -> dict[str, Any]:
    results = json.loads(r["results_json"] or "[]")
    out = {
        "id": r["id"],
        "query": r["query"],
        "params": json.loads(r["params_json"] or "{}"),
        "sources": json.loads(r["sources_json"] or "{}"),
        "result_count": len(results),
        "new_count": r["new_count"],
        "repeats": r["repeats"] or "",
        "created_by": r["created_by"],
        "created_at": str(r["created_at"] or ""),
    }
    return {**out, "results": results} if full else out


def _seen_works(conn: Any, project_id: str) -> set[str]:
    rows = conn.execute(
        "SELECT results_json FROM review_searches WHERE project_id = ?", (project_id,)
    ).fetchall()
    return {item["key"] for r in rows for item in json.loads(r["results_json"] or "[]")}


def record_search(
    repo: Repository,
    project_id: str,
    *,
    query: str,
    params: dict[str, Any],
    source_status: dict[str, Any],
    candidates: list[dict[str, Any]],
    repeats: str = "",
) -> dict[str, Any]:
    """Logs one search. ``new_count`` is how many works no earlier search of the project had shown."""
    results = []
    for c in candidates[:_KEPT]:
        if key := work_key(c):
            identifier = c.get("doi") or (f"arxiv:{c['arxiv_id']}" if c.get("arxiv_id") else "")
            results.append(
                {"key": key, "title": c.get("title", ""), "year": c.get("year"), "identifier": identifier}
            )
    sources = {
        name: {"status": info.get("status", ""), "count": info.get("count", 0)}
        for name, info in source_status.items()
    }
    clean = {k: v for k, v in params.items() if v not in (None, "", False, [])}
    search_id = str(uuid.uuid4())
    with repo.db.connection() as conn:
        seen = _seen_works(conn, project_id)
        fresh = [r for r in results if r["key"] not in seen]
        conn.execute(
            """
            INSERT INTO review_searches
                (id, project_id, query, params_json, sources_json, results_json, new_count, repeats, created_by)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                search_id, project_id, query, json.dumps(clean), json.dumps(sources),
                json.dumps(results, ensure_ascii=False), len(fresh), repeats, actor_tag(),
            ),
        )
        row = conn.execute("SELECT * FROM review_searches WHERE id = ?", (search_id,)).fetchone()
        out = _search_row(row)
    out["new_works"] = fresh
    return out


async def repeat_search(
    repo: Repository, llm_router: LLMRouter, project_id: str, search_id: str
) -> dict[str, Any]:
    """Runs a logged search again, exactly as it was, and says what appeared since."""
    with repo.db.connection() as conn:
        row = conn.execute(
            "SELECT * FROM review_searches WHERE id = ? AND project_id = ?", (search_id, project_id)
        ).fetchone()
    if not row:
        raise AgentActionError(
            "SEARCH_NOT_FOUND",
            f"Search '{search_id}' is not in this project's log.",
            "Read the log first to get valid search IDs.",
            http_status=404,
        )
    before = _search_row(row, full=True)
    params = before["params"]
    # An AI search is logged with the queries the model wrote. Those are what gets repeated: asking the
    # model again would give other words, and the difference would look like new literature.
    res = await search_papers(
        repo,
        llm_router,
        query=before["query"],
        queries=params.get("queries") or None,
        mode="keyword",
        project_id=project_id,
        sources=params.get("sources") or None,
        year_from=params.get("year_from"),
        year_to=params.get("year_to"),
        open_access_only=bool(params.get("open_access_only", False)),
        sort=params.get("sort", "relevance"),
        limit=int(params.get("limit") or 20),
        rerank=False,
        force_refresh=True,
    )
    status = res.get("source_status") or {}
    after = record_search(
        repo,
        project_id,
        query=before["query"],
        params=params,
        source_status=status,
        candidates=res.get("candidates") or [],
        repeats=before["repeats"] or before["id"],
    )
    failed = [name for name, info in status.items() if info.get("status") not in ("ok", "skipped")]
    if failed:
        after["warning"] = f"No answer from {', '.join(failed)}: the comparison is incomplete."
    return after


def record_decision(
    repo: Repository,
    project_id: str,
    *,
    title: str,
    decision: str,
    reason: str,
    identifier: str = "",
    year: int | None = None,
    stage: str = "abstract",
) -> dict[str, Any]:
    if decision not in DECISIONS:
        raise AgentActionError(
            "INVALID_DECISION", f"'{decision}' is not a decision.", f"Use one of: {', '.join(DECISIONS)}."
        )
    if stage not in STAGES:
        raise AgentActionError("INVALID_STAGE", f"'{stage}' is not a stage.", f"Use one of: {', '.join(STAGES)}.")
    if decision == "exclude" and not reason.strip():
        raise AgentActionError(
            "MISSING_REASON", "An exclusion needs its reason.", "Say in one sentence which criterion it fails."
        )
    item = {"title": title}
    if identifier.lower().startswith("10."):
        item["doi"] = identifier
    elif identifier:
        item["arxiv_id"] = identifier
    key = work_key(item)
    if not key:
        raise AgentActionError("MISSING_WORK", "The paper is not identified.", "Pass its DOI, arXiv ID or title.")
    with repo.db.connection() as conn:
        if not identifier:  # the same paper may already be in the log under its DOI
            rows = conn.execute(
                "SELECT results_json FROM review_searches WHERE project_id = ?", (project_id,)
            ).fetchall()
            logged = [r for row in rows for r in json.loads(row["results_json"] or "[]")]
            same = next((r for r in logged if work_key({"title": r["title"]}) == key), None)
            if same:
                key, identifier, year = same["key"], same["identifier"], year or same["year"]
        conn.execute(
            """
            INSERT INTO review_decisions
                (project_id, work_key, title, year, identifier, decision, reason, stage, created_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            ON CONFLICT(project_id, work_key) DO UPDATE SET
                decision = excluded.decision, reason = excluded.reason, stage = excluded.stage,
                created_by = excluded.created_by, updated_at = CURRENT_TIMESTAMP
            """,
            (project_id, key, title.strip() or identifier, year, identifier, decision, reason.strip(), stage, actor_tag()),
        )
    return {"key": key, "title": title, "decision": decision, "reason": reason, "stage": stage}


def delete_decision(repo: Repository, project_id: str, key: str) -> bool:
    with repo.db.connection() as conn:
        cur = conn.execute(
            "DELETE FROM review_decisions WHERE project_id = ? AND work_key = ?", (project_id, key)
        )
        return cur.rowcount > 0


def get_log(repo: Repository, project_id: str, *, full: bool = False) -> dict[str, Any]:
    with repo.db.connection() as conn:
        searches = conn.execute(
            "SELECT * FROM review_searches WHERE project_id = ? ORDER BY created_at DESC, rowid DESC",
            (project_id,),
        ).fetchall()
        decisions = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM review_decisions WHERE project_id = ? ORDER BY updated_at DESC, rowid DESC",
                (project_id,),
            ).fetchall()
        ]
        found = _seen_works(conn, project_id)
    # A paper may be stored with its arXiv ID and found by its DOI, so its title counts too.
    in_library: dict[str, str] = {}
    for p in repo.list_papers(project_id=project_id):
        for fields in ({"doi": p.doi}, {"arxiv_id": p.arxiv_id}, {"title": p.title}):
            if key := work_key(fields):
                in_library[key] = p.id

    def library_id(key: str, title: str) -> str | None:
        return in_library.get(key) or in_library.get(work_key({"title": title}))

    decided = {d["work_key"] for d in decisions}
    pending: dict[str, dict[str, Any]] = {}
    for r in searches:
        for item in json.loads(r["results_json"] or "[]"):
            if item["key"] not in decided:
                pending.setdefault(item["key"], {**item, "paper_id": library_id(item["key"], item["title"])})
    for d in decisions:
        d["key"] = d.pop("work_key")
        d["paper_id"] = library_id(d["key"], d["title"])
        d.pop("project_id", None)
    counts = {name: sum(1 for d in decisions if d["decision"] == name) for name in DECISIONS}
    return {
        "project_id": project_id,
        "counts": {
            "searches": len(searches),
            "results": sum(len(json.loads(r["results_json"] or "[]")) for r in searches),
            "unique": len(found),
            "undecided": len(pending),
            **counts,
        },
        "searches": [_search_row(r, full=full) for r in searches],
        "decisions": decisions,
        "undecided": list(pending.values()),
    }


def _safe_cell(value: Any) -> str:
    """Titles come from the web: a spreadsheet must not run one as a formula."""
    text = str(value if value is not None else "")
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def export_log(repo: Repository, project_id: str, fmt: str) -> str:
    log = get_log(repo, project_id, full=True)
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\n")
        writer.writerow(["title", "year", "identifier", "decision", "stage", "reason", "decided_by", "date"])
        for d in log["decisions"]:
            writer.writerow(
                _safe_cell(d[k])
                for k in ("title", "year", "identifier", "decision", "stage", "reason", "created_by", "updated_at")
            )
        for u in log["undecided"]:
            writer.writerow([_safe_cell(u["title"]), u["year"] or "", _safe_cell(u["identifier"]), "", "", "", "", ""])
        return buf.getvalue()
    project = repo.get_project(project_id)
    c = log["counts"]
    lines = [
        f"# Review log: {project.name if project else project_id}",
        "",
        f"- Searches run: {c['searches']}",
        f"- Records found: {c['results']} ({c['unique']} after removing duplicates)",
        f"- Included: {c['include']}. Excluded: {c['exclude']}. Maybe: {c['maybe']}. "
        f"Not decided: {c['undecided']}",
        "",
        "## Searches",
        "",
    ]
    for s in reversed(log["searches"]):
        sources = ", ".join(
            f"{n} ({i['count']})" if i["status"] == "ok" else f"{n} ({i['status']})"
            for n, i in s["sources"].items()
        )
        limits = ", ".join(f"{k}={v}" for k, v in s["params"].items())
        lines.append(
            f"- {s['created_at']} UTC. `{s['query']}`. {sources}. {s['result_count']} results, "
            f"{s['new_count']} new.{f' Filters: {limits}.' if limits else ''}"
        )
    for name, heading in (("include", "Included"), ("exclude", "Excluded"), ("maybe", "Maybe")):
        rows = [d for d in log["decisions"] if d["decision"] == name]
        if rows:
            lines += ["", f"## {heading}", ""]
            lines += [
                f"- {d['title']} ({d['year'] or 'n.d.'}). {d['identifier']}. {d['reason']}".rstrip(". ") + "."
                for d in rows
            ]
    return "\n".join(lines) + "\n"
