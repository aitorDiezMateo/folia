"""Checks that references exist, that their data is right and that they are not retracted."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from difflib import SequenceMatcher
from typing import Any

import httpx

from backend.agent.auth import AgentActionError
from backend.db.repositories import Repository
from backend.discover import clients
from backend.discover.clients import SourceError, search_arxiv, search_openalex
from backend.discover.merger import normalize_arxiv_id, normalize_doi
from backend.discover.service import _academic_cfg
from backend.research.identity import fold, shares_author, surname, title_similarity

MAX_PER_CALL = 40
#: Agents give up on a call after a minute or so. What is left goes in the next one.
_TIME_LIMIT = 45.0
#: Crossref allows one search a second.
_SEARCH_PAUSE = 1.05
_CACHE_TTL = 7 * 86400
_SAME_TITLE = 0.9
_LIKE_TITLE = 0.75
_DOI_RE = re.compile(r"\b10\.\d{4,9}/[^\s\"<>{}|\\^`]+", re.IGNORECASE)
_ARXIV_RE = re.compile(r"arxiv[:\s./a-z]*?(\d{4}\.\d{4,5}|[a-z-]+(?:\.[a-z]{2})?/\d{7})", re.IGNORECASE)
_YEAR_RE = re.compile(r"\b(1[89]\d{2}|20\d{2})\b")


# ---------- Reading what we are given ----------
def _braced(text: str, start: int) -> int:
    """Index just after the brace that closes the one at ``start``."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "{" and (i == 0 or text[i - 1] != "\\"):
            depth += 1
        elif text[i] == "}" and text[i - 1] != "\\":
            depth -= 1
            if depth == 0:
                return i + 1
    return len(text)


_TEX_ACCENTS = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", "c": "\u0327"}


def _plain_tex(value: str) -> str:
    def accent(match: re.Match[str]) -> str:
        return match.group(2) + _TEX_ACCENTS[match.group(1)]

    value = re.sub(r"\{?\\(['`^\"~c])\s*\{?\\?([A-Za-z])\}?\}?", accent, value)
    value = value.replace(r"\&", "&").replace(r"\%", "%").replace(r"\_", "_")
    return re.sub(r"\s+", " ", re.sub(r"[{}]", "", value)).strip()


def parse_bibtex(text: str) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for match in re.finditer(r"@(\w+)\s*\{", text):
        if match.group(1).lower() in ("comment", "string", "preamble"):
            continue
        end = _braced(text, match.end() - 1)
        key, _, body = text[match.end() : end - 1].partition(",")
        fields: dict[str, str] = {}
        pos = 0
        while field := re.compile(r"\s*,?\s*([A-Za-z][\w-]*)\s*=\s*").match(body, pos):
            pos = field.end()
            if body[pos : pos + 1] == "{":
                stop = _braced(body, pos)
                raw = body[pos + 1 : stop - 1]
            elif body[pos : pos + 1] == '"':
                stop = pos + 1
                while stop < len(body) and (body[stop] != '"' or body[stop - 1] == "\\"):
                    stop += 1
                raw, stop = body[pos + 1 : stop], stop + 1
            else:
                stop = body.find(",", pos)
                stop = len(body) if stop < 0 else stop
                raw = body[pos:stop]
            fields[field.group(1).lower()] = _plain_tex(raw)
            pos = stop
        year = _YEAR_RE.search(fields.get("year", "") or fields.get("date", ""))
        eprint = fields.get("eprint", "")
        entries.append(
            {
                "label": key.strip(),
                "title": fields.get("title", ""),
                "authors": [a.strip() for a in re.split(r"\s+and\s+", fields.get("author", "")) if a.strip()],
                "year": int(year.group(1)) if year else None,
                "doi": normalize_doi(fields.get("doi") or ""),
                "arxiv_id": normalize_arxiv_id(eprint)
                or normalize_arxiv_id(fields.get("doi"))
                or _find_arxiv(fields.get("journal", "")),
                "raw": "",
            }
        )
    return entries


def _find_arxiv(text: str) -> str:
    match = _ARXIV_RE.search(text)
    return normalize_arxiv_id(match.group(1)) if match else ""


def parse_reference(text: str, label: str = "") -> dict[str, Any]:
    """A DOI, an arXiv ID, a title or a whole formatted reference."""
    raw = " ".join(text.split())
    doi = _DOI_RE.search(raw)
    bare = normalize_arxiv_id(raw) if len(raw) < 24 else ""
    identifier_only = bool(bare) or bool(doi and len(raw) - len(doi.group(0)) < 20)
    years = _YEAR_RE.findall(_DOI_RE.sub(" ", raw))
    return {
        "label": label or raw[:80],
        "title": "",
        "authors": [],
        "year": int(years[-1]) if years and not identifier_only else None,
        "doi": normalize_doi(doi.group(0).rstrip(".,;)")) if doi else "",
        "arxiv_id": bare or _find_arxiv(raw),
        "raw": "" if identifier_only else raw,
    }


def title_guess(raw: str) -> str:
    """The title inside a formatted reference, to search with; the first part that is not names."""
    if quoted := re.search(r"[\"\u201c\u00ab]([^\"\u201d\u00bb]{12,})[\"\u201d\u00bb]", raw):
        return quoted.group(1).strip(" ,.")
    for part in re.split(r"(?:\.\)?|[:;)\]])\s+", raw):
        words = re.findall(r"[^\W\d_][\w'-]*", part)
        initials = [w for w in words if len(w.strip("-")) < 2 or w.isupper() or w.lower() in ("and", "et", "al")]
        if len(words) >= 3 and len(initials) < len(words) * 0.3 and part.count(",") < len(words) / 3:
            return part.strip(" ,.")
    return raw[:200]


# ---------- Looking it up ----------
class _Unreachable(Exception):
    pass


class _Lookup:
    def __init__(self, repo: Repository) -> None:
        cfg = _academic_cfg(repo)
        self.repo = repo
        self.email = cfg["crossref_email"]
        self.openalex_key = cfg["openalex_key"]
        self._by_id = asyncio.Semaphore(3)
        self._by_text = asyncio.Semaphore(5)
        self._next_search = 0.0

    async def _wait_for_turn(self) -> None:
        now = asyncio.get_running_loop().time()
        turn = max(now, self._next_search)
        self._next_search = turn + _SEARCH_PAUSE
        await asyncio.sleep(turn - now)

    async def crossref(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any] | None:
        """The JSON message, or None when Crossref does not have it."""
        gate = self._by_text if params else self._by_id
        async with gate:
            for attempt in range(4):
                if params:
                    await self._wait_for_turn()
                try:
                    async with httpx.AsyncClient(timeout=15.0) as client:
                        resp = await client.get(
                            f"https://api.crossref.org/{path}",
                            params=params,
                            headers=clients.polite_headers(self.email),
                        )
                except httpx.HTTPError as exc:
                    raise _Unreachable("Crossref did not answer") from exc
                if resp.status_code == 404:
                    return None
                if resp.status_code == 200:
                    return resp.json().get("message") or {}
                if resp.status_code != 429 or attempt == 3:
                    break
                await asyncio.sleep(1.5 * (attempt + 1))
            raise _Unreachable(f"Crossref answered HTTP {resp.status_code}")

    async def registered_elsewhere(self, doi: str) -> dict[str, Any] | None:
        """DOIs that other agencies issue (DataCite: Zenodo, figshare, arXiv)."""
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(f"https://api.datacite.org/dois/{doi}")
                if resp.status_code == 200:
                    attrs = (resp.json().get("data") or {}).get("attributes") or {}
                    titles = attrs.get("titles") or [{}]
                    return {
                        "title": str(titles[0].get("title") or ""),
                        "authors": [str(c.get("name") or "") for c in attrs.get("creators") or []],
                        "year": attrs.get("publicationYear"),
                        "doi": doi,
                        "source": "DataCite",
                        "notices": [],
                    }
                if resp.status_code != 404:
                    raise _Unreachable(f"DataCite answered HTTP {resp.status_code}")
                resp = await client.get(f"https://doi.org/api/handles/{doi}")
        except httpx.HTTPError as exc:
            raise _Unreachable("The DOI registry did not answer") from exc
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise _Unreachable(f"The DOI registry answered HTTP {resp.status_code}")
        return {"title": "", "authors": [], "year": None, "doi": doi, "source": "doi.org", "notices": []}


def crossref_record(msg: dict[str, Any]) -> dict[str, Any]:
    base = clients.crossref_to_raw(msg) or {}
    notices = [
        {
            "type": str(u.get("type") or ""),
            "doi": str(u.get("DOI") or ""),
            "date": "-".join(f"{p:02d}" for p in ((u.get("updated") or {}).get("date-parts") or [[]])[0]),
        }
        for u in msg.get("updated-by") or []
        if isinstance(u, dict)
    ]
    return {
        "title": base.get("title", ""),
        "authors": base.get("authors", []),
        "year": base.get("year"),
        "venue": base.get("venue", ""),
        "doi": base.get("doi", ""),
        "source": "Crossref",
        "notices": notices,
    }


def _title_in(raw: str, title: str) -> float:
    """How much of the title is printed, in order, inside a formatted reference (0..1)."""
    text, words = fold(raw), fold(title).split()
    if not words:
        return 0.0
    if f" {' '.join(words)} " in f" {text} ":
        return 1.0
    if len(words) < 4:
        return 0.0
    blocks = SequenceMatcher(None, words, text.split(), autojunk=False).get_matching_blocks()
    return sum(b.size for b in blocks if b.size > 1) / len(words)


def _closeness(ref: dict[str, Any], record: dict[str, Any]) -> float:
    if ref["title"]:
        return title_similarity(ref["title"], record["title"])
    return _title_in(ref["raw"], record["title"])


def _differences(ref: dict[str, Any], record: dict[str, Any]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if ref["title"] and record["title"] and title_similarity(ref["title"], record["title"]) < _SAME_TITLE:
        out.append({"field": "title", "given": ref["title"], "found": record["title"]})
    # Online and print years differ by one all the time.
    if ref["year"] and record["year"] and abs(int(ref["year"]) - int(record["year"])) > 1:
        out.append({"field": "year", "given": ref["year"], "found": record["year"]})
    if not shares_author(ref["authors"], record["authors"]):
        out.append({"field": "authors", "given": ref["authors"][:3], "found": record["authors"][:3]})
    if ref["raw"]:
        if record["title"] and _title_in(ref["raw"], record["title"]) < 0.8:
            out.append({"field": "title", "given": ref["raw"][:240], "found": record["title"]})
        printed = set(fold(ref["raw"]).split())
        names = [set(surname(a).split()) for a in record["authors"]]
        if names and not any(n & printed for n in names):
            out.append({"field": "authors", "given": ref["raw"][:120], "found": record["authors"][:3]})
    return out


async def _by_identifier(look: _Lookup, ref: dict[str, Any]) -> dict[str, Any] | None:
    if ref["doi"]:
        msg = await look.crossref(f"works/{ref['doi']}")
        return crossref_record(msg) if msg else await look.registered_elsewhere(ref["doi"])
    try:
        items = await search_arxiv(ref["arxiv_id"], limit=1, timeout=15.0)
    except SourceError as exc:
        raise _Unreachable(exc.message) from exc
    if not items:
        return None
    return {**{k: items[0][k] for k in ("title", "authors", "year", "doi", "arxiv_id")}, "source": "arXiv", "notices": []}


async def _by_text(look: _Lookup, ref: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """Records whose title resembles the reference, best first, and the sources that failed."""
    query = ref["raw"] or " ".join([ref["title"], *ref["authors"][:2], str(ref["year"] or "")])
    records: list[dict[str, Any]] = []
    failed: list[str] = []
    try:
        msg = await look.crossref("works", {"query.bibliographic": query[:400], "rows": 5})
        records += [crossref_record(i) for i in (msg or {}).get("items") or []]
    except _Unreachable as exc:
        failed.append(str(exc))
    # Crossref lacks many conferences, NeurIPS and ICLR among them.
    title = fold(ref["title"] or title_guess(ref["raw"]))
    for name, search in (
        ("OpenAlex", lambda: search_openalex(title, api_key=look.openalex_key, limit=5, timeout=15.0)),
        ("arXiv", lambda: search_arxiv(f'ti:"{title}"', limit=5, timeout=15.0)),
    ):
        if any(_closeness(ref, r) >= _SAME_TITLE and not _differences(ref, r) for r in records):
            break
        try:
            records += [
                {**{k: h[k] for k in ("title", "authors", "year", "venue", "doi", "arxiv_id")}, "source": name, "notices": []}
                for h in await search()
            ]
        except SourceError as exc:
            failed.append(f"{name}: {exc.message}")
    records.sort(key=lambda r: (_closeness(ref, r), -len(_differences(ref, r))), reverse=True)
    return records, failed


def _state(status: str, ref: dict[str, Any], record: dict[str, Any] | None = None, **extra: Any) -> dict[str, Any]:
    out: dict[str, Any] = {"reference": ref["label"], "status": status}
    if record:
        out["found"] = {
            k: v
            for k, v in {
                "title": record["title"],
                "authors": record["authors"][:4],
                "year": record["year"],
                "venue": record.get("venue", ""),
                "doi": record["doi"],
                "arxiv_id": record.get("arxiv_id", ""),
                "source": record["source"],
            }.items()
            if v
        }
        serious = [n for n in record["notices"] if n["type"] in SERIOUS_NOTICES]
        if serious:
            out["retraction"] = serious
        elif record["notices"]:
            out["notices"] = record["notices"]
    out.update({k: v for k, v in extra.items() if v})
    return out


SERIOUS_NOTICES = frozenset(
    {"retraction", "partial_retraction", "withdrawal", "removal", "expression_of_concern"}
)


async def _check_one(look: _Lookup, ref: dict[str, Any]) -> dict[str, Any]:
    key = "reference:v1:" + hashlib.sha256(
        json.dumps({k: ref[k] for k in ("title", "authors", "year", "doi", "arxiv_id", "raw")}).encode()
    ).hexdigest()
    if cached := look.repo.get_discover_cache(key):
        return {**cached, "reference": ref["label"]}
    result = await _resolve(look, ref)
    if result["status"] != "uncertain":
        look.repo.set_discover_cache(key, "reference", result, _CACHE_TTL)
    return result


async def _resolve(look: _Lookup, ref: dict[str, Any]) -> dict[str, Any]:
    has_text = bool(ref["title"] or ref["raw"])
    problems: list[str] = []
    dead_identifier = ""
    if ref["doi"] or ref["arxiv_id"]:
        try:
            record = await _by_identifier(look, ref)
        except _Unreachable as exc:
            problems.append(str(exc))
        else:
            if record:
                diffs = _differences(ref, record)
                return _state("mismatch" if diffs else "verified", ref, record, differences=diffs)
            dead_identifier = ref["doi"] or f"arXiv:{ref['arxiv_id']}"
            if not has_text:
                return _state("not_found", ref, detail=f"{dead_identifier} is not registered.")
    if not has_text:
        return _state("uncertain", ref, detail="; ".join(problems) or "Nothing to look up.")

    records, failed = await _by_text(look, ref)
    problems += failed
    best = records[0] if records else None
    closeness = _closeness(ref, best) if best else 0.0
    if best and closeness >= _SAME_TITLE:
        diffs = _differences(ref, best)
        if dead_identifier:
            diffs.insert(0, {"field": "identifier", "given": dead_identifier, "found": best["doi"]})
        return _state("mismatch" if diffs else "verified", ref, best, differences=diffs)
    if best and closeness >= _LIKE_TITLE:
        return _state("uncertain", ref, best, detail="Similar title, but not clearly the same work.")
    if problems:
        return _state("uncertain", ref, detail="Could not check everywhere: " + "; ".join(problems))
    detail = "No work with this title in Crossref, OpenAlex or arXiv."
    if dead_identifier:
        detail = f"{dead_identifier} is not registered, and no work has this title."
    return _state("not_found", ref, detail=detail)


async def check_references(
    repo: Repository,
    *,
    bibtex: str = "",
    references: list[str] | None = None,
    paper_id: str = "",
    offset: int = 0,
) -> dict[str, Any]:
    refs: list[dict[str, Any]] = parse_bibtex(bibtex) if bibtex.strip() else []
    refs += [parse_reference(r) for r in references or [] if r.strip()]
    if paper_id:
        stored = repo.get_references(paper_id)
        if stored is None and not repo.get_paper(paper_id):
            raise AgentActionError(
                "PAPER_NOT_FOUND",
                f"Paper '{paper_id}' was not found in the local library.",
                "Call `list_papers` to get valid paper IDs.",
                http_status=404,
            )
        refs += [parse_reference(str(r.get("raw") or ""), f"[{r.get('number')}]") for r in stored or []]
    if not refs:
        raise AgentActionError(
            "NO_REFERENCES",
            "There is nothing to check.",
            "Pass `bibtex`, a list of `references` (DOI, arXiv ID or the full reference), or the "
            "`paper_id` of a paper with an extracted bibliography.",
        )
    start = max(0, int(offset))
    batch = refs[start : start + MAX_PER_CALL]
    look = _Lookup(repo)
    tasks = [asyncio.ensure_future(_check_one(look, r)) for r in batch]
    await asyncio.wait(tasks, timeout=_TIME_LIMIT)
    results = [await tasks[0]]
    for task in tasks[1:]:
        if not task.done():
            break
        results.append(task.result())
    for task in tasks:
        task.cancel()  # no effect on the finished ones, which are remembered
    counts: dict[str, int] = {}
    for r in results:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    out: dict[str, Any] = {
        "total": len(refs),
        "checked": len(results),
        "summary": {**counts, "retracted": sum(1 for r in results if r.get("retraction"))},
        "results": results,
    }
    if start + len(results) < len(refs):
        out["next_offset"] = start + len(results)
    return out
