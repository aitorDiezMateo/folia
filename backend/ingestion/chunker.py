from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from typing import Any

from backend.ingestion.parser import clean_extracted_text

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
    chunk_type: str  # text | table | equation
    content: str
    embedded_text: str
    chunk_index: int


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


def _chunk_text_segment(text: str, max_chars: int = 1600, overlap_chars: int = 240) -> list[str]:
    """Splits prose by paragraphs/sentences into ~300-500 token windows with overlap."""
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", text) if p.strip()]
    chunks: list[str] = []
    buf = ""

    for para in paragraphs:
        if len(para) > max_chars:
            if buf:
                chunks.append(buf.strip())
                buf = ""
            # Sentence-level split for very long paragraphs
            sentences = re.split(r"(?<=[.!?])\s+", para)
            sent_buf = ""
            for sent in sentences:
                if len(sent_buf) + len(sent) + 1 <= max_chars:
                    sent_buf = f"{sent_buf} {sent}".strip()
                else:
                    if sent_buf:
                        chunks.append(sent_buf)
                    tail = sent_buf[-overlap_chars:] if len(sent_buf) > overlap_chars else ""
                    sent_buf = f"{tail} {sent}".strip()
            if sent_buf:
                chunks.append(sent_buf)
            continue

        if len(buf) + len(para) + 2 <= max_chars:
            buf = f"{buf}\n\n{para}".strip() if buf else para
        else:
            if buf:
                chunks.append(buf.strip())
            tail = buf[-overlap_chars:] if len(buf) > overlap_chars else ""
            buf = f"{tail}\n\n{para}".strip() if tail else para

    if buf.strip():
        chunks.append(buf.strip())
    return chunks


def chunk_paper_sections(
    *,
    paper_id: str,
    paper_title: str,
    year: int | None,
    sections: list[dict[str, Any]],
) -> list[ChunkDraft]:
    """Produces structure-aware chunks with atomic tables/equations and contextual retrieval headers."""
    drafts: list[ChunkDraft] = []
    year_label = str(year) if year else "n.d."
    chunk_index = 0

    for sec in sections:
        sec_title = str(sec.get("title") or "Document").strip()
        page_start = int(sec.get("page_start") or 1)
        page_end = int(sec.get("page_end") or page_start)
        content = clean_extracted_text(str(sec.get("content") or "")).strip()
        if not content:
            continue

        segments = _split_atomic_segments(content)
        total_segments = max(len(segments), 1)
        for seg_idx, (seg_type, seg_body) in enumerate(segments):
            # Interpolate approximate page number across section span
            if page_end > page_start:
                frac = seg_idx / total_segments
                page_num = page_start + int(frac * (page_end - page_start))
            else:
                page_num = page_start

            header = f"[Paper: {paper_title} ({year_label}) | Sec: {sec_title}]"
            if seg_type in ("table", "equation"):
                # Atomic block: never split
                drafts.append(
                    ChunkDraft(
                        id=str(uuid.uuid4()),
                        paper_id=paper_id,
                        page_number=page_num,
                        section_title=sec_title,
                        chunk_type=seg_type,
                        content=seg_body,
                        embedded_text=f"{header}\n{seg_body}",
                        chunk_index=chunk_index,
                    )
                )
                chunk_index += 1
            else:
                for piece in _chunk_text_segment(seg_body):
                    drafts.append(
                        ChunkDraft(
                            id=str(uuid.uuid4()),
                            paper_id=paper_id,
                            page_number=page_num,
                            section_title=sec_title,
                            chunk_type="text",
                            content=piece,
                            embedded_text=f"{header}\n{piece}",
                            chunk_index=chunk_index,
                        )
                    )
                    chunk_index += 1

    return drafts
