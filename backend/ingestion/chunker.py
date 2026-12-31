from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from backend.ingestion.pages import PageIndex
from backend.ingestion.parser import clean_extracted_text

#: Best size on QASPER questions over full papers (see docs/search-benchmarks.md).
MAX_CHARS = 1200
MAX_TABLE_CHARS = 2400
#: Text before a table or equation that is embedded with it; on its own it has few words.
CONTEXT_CHARS = 300
REFERENCES_RE = re.compile(
    r"^[\d.\s]*(?:references|bibliography|works cited|literature cited|referencias|bibliograf[ií]a)\b", re.I
)

EQUATION_BLOCK_RE = re.compile(
    r"(\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\begin\{(?:equation|align|gather)\*?\}[\s\S]+?\\end\{(?:equation|align|gather)\*?\})"
)
TABLE_BLOCK_RE = re.compile(r"((?:^\|.*\|$\n?){2,})", re.MULTILINE)


@dataclass
class ChunkDraft:
    id: str
    paper_id: str
    page_number: int
    section_title: str
    chunk_type: str  # text | table | equation | reference
    content: str
    embedded_text: str
    chunk_index: int
    page_end: int = 0


def _split_atomic_segments(text: str) -> list[tuple[str, str]]:
    """Splits text into ordered (segment_type, segment_text) while keeping equations and tables atomic."""
    markers: list[tuple[int, int, str, str]] = []
    for m in EQUATION_BLOCK_RE.finditer(text):
        markers.append((m.start(), m.end(), "equation", m.group(1).strip()))
    for m in TABLE_BLOCK_RE.finditer(text):
        markers.append((m.start(), m.end(), "table", m.group(1).strip()))

    markers.sort(key=lambda item: item[0])
    # Deduplicate overlapping spans
    filtered: list[tuple[int, int, str, str]] = []
    last_end = 0
    for start, end, kind, body in markers:
        if start >= last_end and body:
            filtered.append((start, end, kind, body))
            last_end = end

    segments: list[tuple[str, str]] = []
    cursor = 0
    for start, end, kind, body in filtered:
        before = text[cursor:start].strip()
        if before:
            segments.append(("text", before))
        segments.append((kind, body))
        cursor = end
    tail = text[cursor:].strip()
    if tail:
        segments.append(("text", tail))
    return segments


def _chunk_text_segment(text: str, max_chars: int = MAX_CHARS) -> list[str]:
    """Groups whole paragraphs up to ``max_chars``; only an oversized paragraph is split."""
    pieces: list[str] = []
    for para in (p.strip() for p in re.split(r"\n{2,}", text)):
        if not para:
            continue
        if len(para) <= max_chars:
            pieces.append(para)
            continue
        buf = ""
        for sentence in re.split(r"(?<=[.!?])\s+", para):
            if buf and len(buf) + len(sentence) + 1 > max_chars:
                pieces.append(buf)
                buf = ""
            buf = f"{buf} {sentence}".strip()
        if buf:
            pieces.append(buf)

    chunks: list[str] = []
    for piece in pieces:
        if chunks and len(chunks[-1]) + len(piece) + 2 <= max_chars:
            chunks[-1] = f"{chunks[-1]}\n\n{piece}"
        else:
            chunks.append(piece)
    return chunks


def _split_table(table: str, max_chars: int = MAX_TABLE_CHARS) -> list[str]:
    """Long tables are cut between rows, repeating the header in every part."""
    if len(table) <= max_chars:
        return [table]
    rows = table.splitlines()
    head = rows[:2] if len(rows) > 2 and set(rows[1]) <= set("|-: ") else rows[:1]
    parts: list[str] = []
    buf = list(head)
    for row in rows[len(head) :]:
        if len(buf) > len(head) and sum(map(len, buf)) + len(row) > max_chars:
            parts.append("\n".join(buf))
            buf = list(head)
        buf.append(row)
    parts.append("\n".join(buf))
    return parts


def chunk_paper_sections(
    *,
    paper_id: str,
    paper_title: str,
    year: int | None,
    sections: list[dict[str, Any]],
    pages: list[tuple[int, str]] | None = None,
) -> list[ChunkDraft]:
    """Splits sections into passages, each with the page it is printed on.

    ``pages`` is the text of the PDF by page. Without it the page is estimated from the section.
    """
    drafts: list[ChunkDraft] = []
    year_label = str(year) if year else "n.d."
    index = PageIndex(pages or [])

    for sec in sections:
        sec_title = str(sec.get("title") or "Document").strip()
        first = int(sec.get("page_start") or 1)
        last = max(first, int(sec.get("page_end") or first))
        content = clean_extracted_text(str(sec.get("content") or "")).strip()
        if not content:
            continue
        header = f"[Paper: {paper_title} ({year_label}) | Sec: {sec_title}]"
        is_references = bool(REFERENCES_RE.match(sec_title))

        pieces: list[tuple[str, str]] = []
        for kind, body in _split_atomic_segments(content):
            if kind == "text":
                pieces.extend(("text", part) for part in _chunk_text_segment(body))
            elif kind == "table":
                pieces.extend(("table", part) for part in _split_table(body))
            else:
                pieces.append((kind, body))

        page = first
        previous_text = ""
        for i, (kind, body) in enumerate(pieces):
            found = index.locate(body, first, last) if index else None
            if found:
                page, page_end = found
            else:  # equations rarely survive as text: stay on the page of the previous passage
                page = max(page, first + int(i / len(pieces) * (last - first))) if not index else page
                page_end = page
            context = ""
            if kind in ("table", "equation") and previous_text:
                context = previous_text[-CONTEXT_CHARS:].split(" ", 1)[-1] + "\n"
            drafts.append(
                ChunkDraft(
                    id=str(uuid.uuid4()),
                    paper_id=paper_id,
                    page_number=page,
                    page_end=page_end,
                    section_title=sec_title,
                    chunk_type="reference" if is_references else kind,
                    content=body,
                    embedded_text=f"{header}\n{context}{body}",
                    chunk_index=len(drafts),
                )
            )
            if kind == "text":
                previous_text = body

    return drafts
