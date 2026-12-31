from __future__ import annotations

import asyncio
import ipaddress
import re
import socket
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from contextlib import contextmanager
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx

from backend.db.models import PaperOut, ProjectOut
from backend.ingestion.parser import fix_mojibake, is_placeholder_doi, is_placeholder_title

MAX_PDF_BYTES = 80 * 1024 * 1024
_S2_FIELDS = "title,authors,year,venue,externalIds,abstract,tldr,url,citationCount,openAccessPdf"


def _make_citekey(title: str, authors: list[str], year: int | None) -> str:
    first_author = "paper"
    if authors:
        parts = re.findall(r"[A-Za-z]+", authors[0])
        if parts:
            first_author = parts[-1].lower()
    yr = str(year) if year else "nd"
    words = [w.lower() for w in re.findall(r"[A-Za-z]{4,}", title)]
    kw = words[0] if words else "ref"
    return f"{first_author}{yr}{kw}"


def _parse_author_csl(name: str) -> dict[str, str]:
    parts = [p for p in name.strip().split() if p]
    if not parts:
        return {"literal": "Unknown"}
    if len(parts) == 1:
        return {"family": parts[0]}
    return {"given": " ".join(parts[:-1]), "family": parts[-1]}


def build_csl_json(
    *,
    title: str,
    authors: list[str],
    year: int | None = None,
    doi: str = "",
    arxiv_id: str = "",
    venue: str = "",
    abstract: str = "",
) -> dict[str, Any]:
    citekey = _make_citekey(title, authors, year)
    csl: dict[str, Any] = {
        "id": citekey,
        "type": "article-journal" if venue else "article",
        "title": title,
        "author": [_parse_author_csl(a) for a in authors],
    }
    if year:
        csl["issued"] = {"date-parts": [[year]]}
    if doi:
        csl["DOI"] = doi
        csl["URL"] = f"https://doi.org/{doi}"
    elif arxiv_id:
        csl["URL"] = f"https://arxiv.org/abs/{arxiv_id}"
        csl["note"] = f"arXiv:{arxiv_id}"
    if venue:
        csl["container-title"] = venue
    if abstract:
        csl["abstract"] = abstract[:1200]
    return csl


async def fetch_crossref(doi: str, email: str = "") -> dict[str, Any] | None:
    if not doi:
        return None
    contact = f" (mailto:{email.strip()})" if email.strip() else ""
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(
                f"https://api.crossref.org/works/{doi}",
                headers={"User-Agent": f"Folia/1.0{contact}"},
            )
            if resp.status_code != 200:
                return None
            msg = resp.json().get("message", {})
            titles = msg.get("title") or []
            title = titles[0] if titles else ""
            authors = []
            for a in msg.get("author") or []:
                full = f"{a.get('given', '')} {a.get('family', '')}".strip()
                if full:
                    authors.append(full)
            year = None
            for key in ("published-print", "published-online", "issued", "created"):
                dp = (msg.get(key) or {}).get("date-parts") or []
                if dp and dp[0]:
                    year = int(dp[0][0])
                    break
            venues = msg.get("container-title") or []
            venue = venues[0] if venues else ""
            abstract = re.sub(r"<[^>]+>", "", msg.get("abstract") or "").strip()
            return {
                "title": title,
                "authors": authors,
                "year": year,
                "doi": doi,
                "venue": venue,
                "abstract": abstract,
            }
    except Exception:
        return None


async def fetch_arxiv(arxiv_id: str) -> dict[str, Any] | None:
    if not arxiv_id:
        return None
    clean_id = re.sub(r"^arXiv:", "", arxiv_id, flags=re.I).strip()
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(f"https://export.arxiv.org/api/query?id_list={clean_id}")
            if resp.status_code != 200:
                return None
            root = ET.fromstring(resp.text)
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            entry = root.find("atom:entry", ns)
            if entry is None:
                return None
            title = re.sub(r"\s+", " ", (entry.findtext("atom:title", "", ns) or "")).strip()
            summary = re.sub(r"\s+", " ", (entry.findtext("atom:summary", "", ns) or "")).strip()
            published = entry.findtext("atom:published", "", ns) or ""
            year = int(published[:4]) if len(published) >= 4 and published[:4].isdigit() else None
            authors = [
                (a.findtext("atom:name", "", ns) or "").strip()
                for a in entry.findall("atom:author", ns)
            ]
            authors = [a for a in authors if a]
            return {
                "title": title,
                "authors": authors,
                "year": year,
                "arxiv_id": clean_id,
                "venue": "arXiv",
                "abstract": summary,
            }
    except Exception:
        return None


def _s2_record(data: dict[str, Any]) -> dict[str, Any]:
    ext = data.get("externalIds") or {}
    return {
        "title": fix_mojibake(data.get("title") or ""),
        "authors": [fix_mojibake(a["name"]) for a in data.get("authors") or [] if a.get("name")],
        "year": data.get("year"),
        "doi": ext.get("DOI") or "",
        "arxiv_id": ext.get("ArXiv") or "",
        "venue": fix_mojibake(data.get("venue") or ""),
        "abstract": fix_mojibake(data.get("abstract") or ""),
        "tldr": (data.get("tldr") or {}).get("text") or "",
        "url": data.get("url") or "",
        "citation_count": data.get("citationCount") or 0,
        "pdf_url": (data.get("openAccessPdf") or {}).get("url") or "",
    }


async def fetch_semantic_scholar(query: str, api_key: str = "") -> dict[str, Any] | None:
    if not query or len(query.strip()) < 4:
        return None
    headers = {"x-api-key": api_key.strip()} if api_key.strip() else {}
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(
                "https://api.semanticscholar.org/graph/v1/paper/search",
                params={"query": query.strip()[:200], "limit": 1, "fields": _S2_FIELDS},
                headers=headers,
            )
            if resp.status_code != 200:
                return None
            data = resp.json().get("data") or []
            return _s2_record(data[0]) if data else None
    except Exception:
        return None


async def fetch_semantic_scholar_paper(paper_ref: str, api_key: str = "") -> dict[str, Any] | None:
    """Exact lookup by ``DOI:<doi>`` or ``ARXIV:<id>``."""
    if not paper_ref:
        return None
    headers = {"x-api-key": api_key.strip()} if api_key.strip() else {}
    try:
        async with httpx.AsyncClient(timeout=6.0) as client:
            resp = await client.get(
                f"https://api.semanticscholar.org/graph/v1/paper/{paper_ref}",
                params={"fields": _S2_FIELDS},
                headers=headers,
            )
            return _s2_record(resp.json()) if resp.status_code == 200 else None
    except Exception:
        return None


_BLOCKED_HOST_SUFFIXES = (".localhost", ".local", ".internal")
_MAX_PDF_REDIRECTS = 5
_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


def _is_public_ip(addr: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    return not (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
    )


async def is_safe_public_url(url: str) -> bool:
    """Reject non-HTTP schemes, local/internal hostnames, and private/loopback/metadata IPs."""
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in ("localhost", "0.0.0.0") or host.endswith(_BLOCKED_HOST_SUFFIXES):
        return False
    try:
        ip = ipaddress.ip_address(host)
        return _is_public_ip(ip)
    except ValueError:
        pass
    try:
        infos = await asyncio.to_thread(socket.getaddrinfo, host, None, type=socket.SOCK_STREAM)
    except OSError:
        return False
    if not infos:
        return False
    for info in infos:
        raw_ip = info[4][0]
        try:
            ip = ipaddress.ip_address(raw_ip)
        except ValueError:
            return False
        if not _is_public_ip(ip):
            return False
    return True


@contextmanager
def discard_on_error(path: Path) -> Iterator[None]:
    """Deletes a file that Folia just wrote if the paper it belongs to is not saved after all."""
    try:
        yield
    except BaseException:  # also a call that was cancelled halfway
        path.unlink(missing_ok=True)
        raise


async def download_pdf(url: str, target: Path) -> bool:
    """Saves ``url`` to ``target`` only if it is a public HTTP(S) PDF of reasonable size."""
    current_url = (url or "").strip()
    if not current_url.lower().startswith(("http://", "https://")):
        return False
    try:
        async with httpx.AsyncClient(timeout=20.0, follow_redirects=False) as client:
            for _ in range(_MAX_PDF_REDIRECTS + 1):
                if not await is_safe_public_url(current_url):
                    return False
                async with client.stream("GET", current_url) as resp:
                    if resp.status_code in _REDIRECT_STATUSES:
                        location = (resp.headers.get("location") or "").strip()
                        if not location:
                            return False
                        current_url = urljoin(current_url, location)
                        continue
                    if resp.status_code != 200:
                        return False
                    data = bytearray()
                    async for chunk in resp.aiter_bytes():
                        data.extend(chunk)
                        if len(data) > MAX_PDF_BYTES or (len(data) >= 4 and data[:4] != b"%PDF"):
                            return False
                    if data[:4] != b"%PDF":
                        return False
                    target.write_bytes(bytes(data))
                    return True
        return False
    except Exception:
        return False


def titles_match(left: str, right: str) -> bool:
    def normalize(value: str) -> str:
        return re.sub(r"[\W_]+", " ", value.lower()).strip()

    a, b = normalize(left), normalize(right)
    return bool(a and b) and SequenceMatcher(None, a, b).ratio() >= 0.9


async def resolve_metadata(
    *,
    title: str,
    authors: list[str],
    year: int | None,
    doi: str = "",
    arxiv_id: str = "",
    abstract: str = "",
    venue: str = "",
    enable_remote: bool = True,
) -> dict[str, Any]:
    if is_placeholder_doi(doi):
        doi = ""
    resolved = {
        "title": title,
        "authors": authors,
        "year": year,
        "doi": doi,
        "arxiv_id": arxiv_id,
        "venue": venue,
        "abstract": abstract,
    }
    if enable_remote:
        remote: dict[str, Any] | None = None
        if doi:
            remote = await fetch_crossref(doi)
        elif arxiv_id:
            remote = await fetch_arxiv(arxiv_id)
        if not remote and title and len(title) > 12 and not is_placeholder_title(title):
            # A title search can return a different paper; accept only a close match.
            candidate = await fetch_semantic_scholar(title)
            if candidate and titles_match(title, candidate["title"]):
                remote = candidate

        if remote:
            if remote.get("title") and not is_placeholder_title(remote["title"]):
                resolved["title"] = fix_mojibake(remote["title"])
            if remote.get("authors"):
                resolved["authors"] = [fix_mojibake(a) for a in remote["authors"]]
            if remote.get("year"):
                resolved["year"] = remote["year"]
            if not is_placeholder_doi(remote.get("doi") or "") and not resolved["doi"]:
                resolved["doi"] = remote["doi"]
            if remote.get("arxiv_id") and not resolved["arxiv_id"]:
                resolved["arxiv_id"] = remote["arxiv_id"]
            if remote.get("venue"):
                resolved["venue"] = fix_mojibake(remote["venue"])
            if remote.get("abstract") and len(remote["abstract"]) > len(resolved["abstract"]):
                resolved["abstract"] = fix_mojibake(remote["abstract"])

    resolved["csl_json"] = build_csl_json(
        title=resolved["title"],
        authors=resolved["authors"],
        year=resolved["year"],
        doi=resolved["doi"],
        arxiv_id=resolved["arxiv_id"],
        venue=resolved["venue"],
        abstract=resolved["abstract"],
    )
    return resolved


async def lookup_citation_info(
    citation_query: str, local_papers: list[PaperOut], enable_remote: bool = True
) -> dict[str, Any]:
    """Resolves an inline citation [14] or reference string against local workspace and Semantic Scholar."""
    q_lower = citation_query.lower()
    matched_local: PaperOut | None = None
    for p in local_papers:
        if (p.title and p.title.lower() in q_lower) or (len(q_lower) > 12 and q_lower in p.title.lower()):
            matched_local = p
            break
        if p.doi and p.doi.lower() in q_lower:
            matched_local = p
            break

    if matched_local:
        return {
            "found": True,
            "in_workspace": True,
            "local_paper_id": matched_local.id,
            "local_status": matched_local.status,
            "title": matched_local.title,
            "authors": matched_local.authors,
            "year": matched_local.year,
            "venue": matched_local.venue,
            "tldr": matched_local.short_summary or matched_local.abstract[:280],
            "url": f"https://doi.org/{matched_local.doi}" if matched_local.doi else "",
        }

    quoted = re.search(r"[“\"]([^”\"]{12,})[”\"]", citation_query)
    search_query = quoted.group(1).strip(" ,.") if quoted else citation_query
    remote = await fetch_semantic_scholar(search_query) if enable_remote else None
    if remote and remote.get("title"):
        return {
            "found": True,
            "in_workspace": False,
            "local_paper_id": None,
            "local_status": None,
            "title": remote["title"],
            "authors": remote.get("authors", []),
            "year": remote.get("year"),
            "venue": remote.get("venue", ""),
            "tldr": remote.get("tldr") or (remote.get("abstract") or "")[:280],
            "url": remote.get("url", ""),
            "citation_count": remote.get("citation_count", 0),
        }

    return {
        "found": False,
        "in_workspace": False,
        "local_paper_id": None,
        "local_status": None,
        "title": citation_query[:180],
        "authors": [],
        "year": None,
        "venue": "",
        "tldr": "Reference extracted from document bibliography.",
        "url": "",
    }


def _escape_bib(text: str) -> str:
    return text.replace("{", "\\{").replace("}", "\\}").replace("\n", " ").strip()


def generate_bibtex(papers: list[PaperOut]) -> str:
    entries: list[str] = []
    used_keys: set[str] = set()
    for p in papers:
        base_key = (p.csl_json.get("id") if isinstance(p.csl_json, dict) else None) or _make_citekey(
            p.title, p.authors, p.year
        )
        key = base_key
        suffix = 2
        while key in used_keys:
            key = f"{base_key}_{suffix}"
            suffix += 1
        used_keys.add(key)

        author_field = " and ".join(p.authors) if p.authors else "Unknown"
        entry_type = "inproceedings" if "conference" in p.venue.lower() or "proc" in p.venue.lower() else "article"
        lines = [
            f"@{entry_type}{{{key},",
            f"  title = {{{_escape_bib(p.title)}}},",
            f"  author = {{{_escape_bib(author_field)}}},",
        ]
        if p.year:
            lines.append(f"  year = {{{p.year}}},")
        if p.venue:
            venue_field = "booktitle" if entry_type == "inproceedings" else "journal"
            lines.append(f"  {venue_field} = {{{_escape_bib(p.venue)}}},")
        if p.doi:
            lines.append(f"  doi = {{{p.doi}}},")
        if p.arxiv_id:
            lines.append(f"  eprint = {{{p.arxiv_id}}},")
            lines.append("  archivePrefix = {arXiv},")
        lines.append("}")
        entries.append("\n".join(lines))
    return "\n\n".join(entries) + ("\n" if entries else "")


def sync_project_bib(project: ProjectOut, papers: list[PaperOut]) -> str:
    bib_content = generate_bibtex(papers)
    if project.bib_export_path:
        try:
            target = Path(project.bib_export_path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(bib_content, encoding="utf-8")
        except Exception:
            pass
    return bib_content
