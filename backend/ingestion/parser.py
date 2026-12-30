from __future__ import annotations

import logging
import re
import threading
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pymupdf

logger = logging.getLogger(__name__)

# MuPDF is not thread-safe; share this lock across parsing, references, and figure extraction.
PYMUPDF_LOCK = threading.RLock()

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)")
PLACEHOLDER_DOI_RE = re.compile(r"x{4,}|0000", re.IGNORECASE)
ARXIV_RE = re.compile(r"(?:arXiv:|arxiv\.org/(?:abs|pdf)/)\s*(\d{4}\.\d{4,5}(?:v\d+)?)", re.IGNORECASE)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$")
NUM_HEADING_RE = re.compile(
    r"^(?:\*\*)?((?:\d+(?:\.\d+)*|[IVX]+)\.?\s+[A-Z][A-Za-z0-9 ,:\-–—()]{2,80})(?:\*\*)?$"
)
KNOWN_SECTIONS = {
    "abstract",
    "introduction",
    "background",
    "related work",
    "preliminaries",
    "methodology",
    "method",
    "methods",
    "approach",
    "architecture",
    "experiments",
    "experimental setup",
    "evaluation",
    "results",
    "discussion",
    "limitations",
    "conclusion",
    "conclusions",
    "references",
    "appendix",
    "acknowledgments",
    "acknowledgements",
}

_PLACEHOLDER_TITLE_RE = re.compile(
    r"paper title \(use style|type of the paper|^untitled|^ieee\b.{0,20}$|^microsoft word|"
    r"^(la)?tex( document| with hyperref.*)?$|\.(docx?|tex|dvi|pdf)$|^(paper|manuscript|title)\s*\d*$|"
    r"^conference paper title",
    re.IGNORECASE,
)
_NOT_TITLE_RE = re.compile(
    r"^(arxiv:|article$|review$|communication$|preprint\b|technical report$|abstract\b|keywords\b|"
    r"type of the paper|eng\.?\s*proc|proceedings\b|published\b|accepted\b|submitted\b|"
    r"\d+(st|nd|rd|th) (international )?conference|isbn\b|issn\b|978-|https?://|doi:|vol(ume)?\.? \d)|"
    r"provided proper attribution|grants permission to|reproduce the tables|scholarly works|©|978-\d",
    re.IGNORECASE,
)
_NOTICE_RE = re.compile(
    r"provided proper attribution|grants permission to reproduce", re.IGNORECASE
)
_PLACEHOLDER_AUTHORS = {"ieee", "author", "authors", "admin", "administrator", "user", "unknown", "owner"}
_AFFILIATION_RE = re.compile(
    r"\b(universit\w*|institut\w*|faculty|engineering|school|department|dept|laborator\w*|labs?|"
    r"research|google|brain|microsoft|meta|energy|cent(er|re)|college|inc|ltd|gmbh|company|corporation|"
    r"foundation|pool|technolog\w*|sciences?|academy|parque|campus|avenue|street|road|editor|"
    r"abstract|article|spain|france|germany|italy|china|usa|india|japan|canada)\b",
    re.IGNORECASE,
)
_NAME_PARTICLES = {
    "de", "del", "da", "van", "von", "der", "den", "la", "le", "di", "du", "el", "bin", "al",
    "y", "e", "dos", "das", "ten", "ter",
}
_REF_HEADING_RE = re.compile(r"^(?:(?:\d+|[IVX]+)\.?\s+)?(references|bibliography)\s*:?$", re.IGNORECASE)
_REF_STOP_RE = re.compile(
    r"^(appendix|appendices|disclaimer|publisher.?s note|attention visualizations|biograph|"
    r"acknowledg|supplementary|author biograph)",
    re.IGNORECASE,
)
_ABSTRACT_START_RE = re.compile(r"^abstract\b\s*[—–\-:.]*\s*", re.IGNORECASE)
_ABSTRACT_STOP_RE = re.compile(
    r"^(keywords?\b|key words\b|index terms\b|ccs concepts\b|(?:(?:1|I)\.?\s*)?introduction\s*$|"
    r"(?:\d+|[IVX]+)\.\s+[A-Z][\w &\-]{2,60}$|[∗*†‡]|\d+(st|nd|rd|th) conference)",
    re.IGNORECASE,
)
_WORD_RE = re.compile(r"[^\W\d_]+(?:-[^\W\d_]+)*")
_MOJIBAKE_RE = re.compile("Ã[\x80-\xbf]|Â[\x80-\xbf]|â€|Ã[ƒ‚„…†‡ˆ‰Š‹ŒŽ‘’“”•–—˜™š›œžŸ]")
_LIGATURES = str.maketrans({"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl", "ﬃ": "ffi", "ﬄ": "ffl"})

# Spans where underscores and tags are meaningful: code, LaTeX and URLs.
_VERBATIM_RE = re.compile(
    r"```[\s\S]*?```|`[^`\n]*`|\$\$[\s\S]+?\$\$|\\\[[\s\S]+?\\\]|\\\([\s\S]+?\\\)|"
    r"\\begin\{(?P<env>\w+\*?)\}[\s\S]+?\\end\{(?P=env)\}|"
    r"\$(?![\s$])[^$\n]+?(?<![\s\\$])\$|https?://[^\s<>()\[\]]+"
)
# PyMuPDF4LLM wraps italic runs in underscores; intraword ones (W_Q, is_normal) are real names.
_ITALIC_RE = re.compile(r"(?<![\w\\])_(?![_\s])([^_\n|]*?[^_\s\\|])_(?!\w)")
_GLUED_ITALIC_RE = re.compile(r"(?<![\w\\])_([^\W_])_(?=[^\W\d_])")
# Italic punctuation splitting a number in table cells ("2_.3·_10") or operator ("_×_10").
_SPLIT_NUMBER_RE = re.compile(r"(?<=\d)_([.,·×][\d.,·× ]*)_")
_ITALIC_OPERATOR_RE = re.compile(r"(?<![\w\\])_([×·±∈≤≥=+−])_(?=\w)")
# A numeric superscript after a digit, ")" or one-letter symbol is a power, not a footnote mark.
_EXPONENT_RE = re.compile(
    r"(?:(?<=[\d)])|(?<=[^\W\d_])(?<![^\W\d_]{2}))<sup>\s*([-−+]?\d{1,3})\s*</sup>"
)
_BREAK_TAG_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
_INLINE_TAG_RE = re.compile(r"</?(?:sup|sub|u)\b[^<>]*>", re.IGNORECASE)


@dataclass
class ParsedPage:
    page_number: int
    markdown: str
    text: str


@dataclass
class ParsedDocument:
    title: str
    authors: list[str]
    year: int | None
    doi: str
    arxiv_id: str
    abstract: str
    page_count: int
    full_markdown: str
    pages: list[ParsedPage] = field(default_factory=list)
    sections: list[dict[str, Any]] = field(default_factory=list)
    references: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class _Line:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    size: float
    styled: bool  # bold / italic / medium weight
    horizontal: bool
    spans: list[dict[str, Any]]
    block: int
    noise: bool = False


@dataclass
class _Layout:
    lines: list[_Line]
    widths: list[float]
    heights: list[float]


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------
def fix_mojibake(text: str) -> str:
    """Repairs UTF-8 text that was wrongly decoded as Latin-1/CP1252 (``GarcÃ­a`` -> ``García``)."""
    if not text or not _MOJIBAKE_RE.search(text):
        return text

    def repair(match: re.Match[str]) -> str:
        token = match.group(0)
        if not _MOJIBAKE_RE.search(token):
            return token
        for codec in ("latin-1", "cp1252"):
            try:
                return token.encode(codec).decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
        return token

    # Split on ASCII whitespace only: a non-breaking space can be half of a mangled character.
    return re.sub(r"[^ \t\r\n]+", repair, text)


def _clean_text(text: str) -> str:
    return fix_mojibake(text or "").translate(_LIGATURES)


def _clean_markup(text: str) -> str:
    text = _SPLIT_NUMBER_RE.sub(r"\1", text)
    text = _ITALIC_OPERATOR_RE.sub(r"\1", text)
    text = _ITALIC_RE.sub(r"\1", text)
    text = _GLUED_ITALIC_RE.sub(r"\1_", text)
    text = _EXPONENT_RE.sub(r"^\1", text)
    text = _BREAK_TAG_RE.sub(" ", text)
    return _INLINE_TAG_RE.sub("", text).replace("\ufffd", "")


def clean_extracted_text(text: str) -> str:
    """Strips HTML tags and italic-underscore noise, leaving code, LaTeX and tables intact."""
    if not text:
        return ""
    out: list[str] = []
    cursor = 0
    for match in _VERBATIM_RE.finditer(text):
        out.append(_clean_markup(text[cursor : match.start()]))
        out.append(match.group(0))
        cursor = match.end()
    out.append(_clean_markup(text[cursor:]))
    return "".join(out)


def is_placeholder_doi(doi: str) -> bool:
    return not doi or bool(PLACEHOLDER_DOI_RE.search(doi))


def is_placeholder_title(title: str) -> bool:
    cleaned = (title or "").strip()
    return len(cleaned) < 4 or bool(_PLACEHOLDER_TITLE_RE.search(cleaned))


def find_doi(text: str) -> str:
    """First real (non-placeholder) DOI in the text."""
    for match in DOI_RE.finditer(text or ""):
        doi = match.group(1).rstrip(".,;:")
        while doi.endswith(")") and doi.count(")") > doi.count("("):
            doi = doi[:-1].rstrip(".,;:")
        if not is_placeholder_doi(doi):
            return doi
    return ""


def _build_vocab(lines: list[str]) -> set[str]:
    """Words that appear whole in the document, used to decide how to join hyphenated line breaks."""
    vocab: set[str] = set()
    broken = False
    for line in lines:
        words = _WORD_RE.findall(line)
        if broken and words:
            words = words[1:]
        broken = line.rstrip().endswith("-")
        if broken and words:
            words = words[:-1]
        vocab.update(w.lower() for w in words)
    return vocab


def _join_lines(parts: list[str], vocab: set[str]) -> str:
    out = ""
    for raw in parts:
        nxt = re.sub(r"\s+", " ", raw).strip()
        if not nxt:
            continue
        if not out:
            out = nxt
            continue
        last = out.rsplit(" ", 1)[-1]
        if "/" in last and (last[-1] in "-_/=" or ("://" in last and last[-1] == ".")):
            out += nxt  # wrapped URL or DOI
        elif out.endswith("\xad"):
            out = out[:-1] + nxt
        elif out.endswith("-") and len(out) > 1 and out[-2].isalpha():
            head = _WORD_RE.findall(last[:-1])
            tail = _WORD_RE.match(nxt)
            a = head[-1].lower() if head else ""
            b = tail.group(0).lower() if tail else ""
            if not nxt[0].islower() or "-" in b or f"{a}-{b}" in vocab:
                out += nxt
            elif a + b not in vocab and len(a) >= 3 and len(b) >= 3 and a in vocab and b in vocab:
                out += nxt
            else:
                out = out[:-1] + nxt
        else:
            out = f"{out} {nxt}"
    return out


# ---------------------------------------------------------------------------
# Layout analysis
# ---------------------------------------------------------------------------
def _read_layout(doc: pymupdf.Document) -> _Layout:
    lines: list[_Line] = []
    widths: list[float] = []
    heights: list[float] = []
    block_id = 0
    for page_index, page in enumerate(doc):
        widths.append(page.rect.width)
        heights.append(page.rect.height)
        for block in page.get_text("dict")["blocks"]:
            if block.get("type") != 0:
                continue
            block_id += 1
            for raw in block["lines"]:
                spans = raw["spans"]
                text = _clean_text("".join(s["text"] for s in spans))
                if not text.strip():
                    continue
                visible = [s for s in spans if s["text"].strip()]
                main = max(visible, key=lambda s: len(s["text"]))
                styled = bool(main["flags"] & (2 | 16)) or any(
                    k in main["font"] for k in ("Bold", "Medi", "Ital", "-Bo")
                )
                x0, y0, x1, y1 = raw["bbox"]
                lines.append(
                    _Line(
                        page=page_index,
                        x0=x0,
                        y0=y0,
                        x1=x1,
                        y1=y1,
                        text=text,
                        size=max(s["size"] for s in visible),
                        styled=styled,
                        horizontal=abs(raw["dir"][0]) > 0.9,
                        spans=spans,
                        block=block_id,
                    )
                )
    layout = _Layout(lines=lines, widths=widths, heights=heights)
    _mark_noise(layout)
    return layout


def _mark_noise(layout: _Layout) -> None:
    """Flags arXiv stamps, permission notices, margin line numbers, running headers/footers."""
    lines, widths, heights = layout.lines, layout.widths, layout.heights
    page_count = len(widths)

    def in_margin(ln: _Line) -> bool:
        w = widths[ln.page]
        return ln.text.strip().isdigit() and (ln.x0 > w * 0.9 or ln.x1 < w * 0.1)

    margin_per_page: dict[int, int] = defaultdict(int)
    for ln in lines:
        if in_margin(ln):
            margin_per_page[ln.page] += 1
    has_line_numbers = any(n >= 8 for n in margin_per_page.values())

    def in_edge_zone(ln: _Line) -> bool:
        h = heights[ln.page]
        return ln.y1 < h * 0.08 or ln.y0 > h * 0.92

    def normalized(ln: _Line) -> str:
        return re.sub(r"\d+", "#", ln.text.strip().lower())

    repeated: dict[str, set[int]] = defaultdict(set)
    for ln in lines:
        if in_edge_zone(ln):
            repeated[normalized(ln)].add(ln.page)
    threshold = max(2, min(3, page_count))

    notice_blocks = {ln.block for ln in lines if ln.page == 0 and _NOTICE_RE.search(ln.text)}
    sidebar = any(
        ln.page == 0
        and ln.x1 < widths[0] * 0.3
        and re.match(r"(academic editor|copyright:|published:|received:|citation:)", ln.text.strip(), re.I)
        for ln in lines
    )

    for ln in lines:
        text = ln.text.strip()
        if ln.block in notice_blocks or (not ln.horizontal and ARXIV_RE.search(text)):
            ln.noise = True
        elif has_line_numbers and in_margin(ln):
            ln.noise = True
        elif in_edge_zone(ln) and (
            text.isdigit()
            or len(repeated[normalized(ln)]) >= threshold
            or re.match(r"(_?eng\. proc\.|https://doi\.org/10\.\d+/x{4}|\d+ of \d+$)", text, re.I)
        ):
            ln.noise = True
        elif (
            sidebar
            and ln.page == 0
            and ln.x1 < widths[0] * 0.3
            and ln.y0 > heights[0] * 0.5
            and ln.size <= 8.0
        ):
            ln.noise = True


def _merge_rows(lines: list[_Line]) -> list[_Line]:
    """Joins fragments sharing a baseline (justified words, list markers) into single lines."""
    rows: list[list[_Line]] = []
    for ln in sorted(lines, key=lambda item: ((item.y0 + item.y1) / 2, item.x0)):
        mid = (ln.y0 + ln.y1) / 2
        if rows:
            ref = rows[-1][0]
            if abs(mid - (ref.y0 + ref.y1) / 2) < 0.4 * max(ln.size, ref.size):
                rows[-1].append(ln)
                continue
        rows.append([ln])

    merged: list[_Line] = []
    for row in rows:
        row.sort(key=lambda item: item.x0)
        main = max(row, key=lambda item: len(item.text))
        merged.append(
            _Line(
                page=main.page,
                x0=row[0].x0,
                y0=min(r.y0 for r in row),
                x1=max(r.x1 for r in row),
                y1=max(r.y1 for r in row),
                text=re.sub(r"\s+", " ", " ".join(r.text for r in row)).strip(),
                size=main.size,
                styled=main.styled,
                horizontal=True,
                spans=[s for r in row for s in r.spans],
                block=row[0].block,
            )
        )
    return merged


def _reading_order(layout: _Layout) -> list[_Line]:
    """Noise-free lines in human reading order, handling two-column pages."""
    by_page: dict[int, list[_Line]] = defaultdict(list)
    for ln in layout.lines:
        if ln.horizontal and not ln.noise:
            by_page[ln.page].append(ln)

    ordered: list[_Line] = []
    for page_index in sorted(by_page):
        lines = by_page[page_index]
        mid = layout.widths[page_index] / 2
        left = sum(1 for ln in lines if ln.x1 <= mid + 10)
        right = sum(1 for ln in lines if ln.x0 >= mid - 10 and len(ln.text) > 15)
        if left < 8 or right < 8:
            ordered.extend(_merge_rows(lines))
            continue
        full = sorted(
            (ln for ln in lines if ln.x0 < mid - 20 and ln.x1 > mid + 20), key=lambda item: item.y0
        )
        full_ids = {id(ln) for ln in full}
        rest = [ln for ln in lines if id(ln) not in full_ids]
        previous = -1.0
        bounds = [ln.y0 for ln in full] + [float("inf")]
        for i, bound in enumerate(bounds):
            band = [ln for ln in rest if previous <= ln.y0 < bound]
            ordered.extend(_merge_rows([ln for ln in band if (ln.x0 + ln.x1) / 2 < mid]))
            ordered.extend(_merge_rows([ln for ln in band if (ln.x0 + ln.x1) / 2 >= mid]))
            if i < len(full):
                ordered.append(full[i])
            previous = bound
    return ordered


def _span_text_without_superscripts(line: _Line, replacement: str) -> str:
    parts = [replacement if (s["flags"] & 1) else s["text"] for s in line.spans]
    return _clean_text("".join(parts))


def _body_size(layout: _Layout) -> float:
    weights: dict[float, int] = defaultdict(int)
    for ln in layout.lines:
        if not ln.noise:
            weights[round(ln.size, 1)] += len(ln.text)
    return max(weights, key=lambda k: weights[k]) if weights else 10.0


def _layout_title(layout: _Layout, vocab: set[str]) -> tuple[str, float, bool]:
    """Returns (title, bottom y on page 1, whether it is set in a headline size)."""
    if not layout.heights:
        return "", 0.0, False
    height = layout.heights[0]
    lines = sorted(
        (
            ln
            for ln in layout.lines
            if ln.page == 0
            and ln.horizontal
            and not ln.noise
            and ln.y0 < height * 0.6
            and not _NOT_TITLE_RE.search(ln.text.strip())
            and len(re.findall(r"[^\W\d_]", ln.text)) >= 3
        ),
        key=lambda item: (item.y0, item.x0),
    )
    if not lines:
        return "", 0.0, False

    body = _body_size(layout)
    for size in sorted({round(ln.size, 1) for ln in lines}, reverse=True):
        headline = size > body * 1.15
        if not headline:
            break
        group: list[_Line] = []
        for ln in lines:
            if abs(ln.size - size) > 0.8:
                if group:
                    break
                continue
            if group and ln.y0 - group[-1].y1 > size * 1.2:
                break
            group.append(ln)
        title = _finish_title(group, vocab)
        if len(title) >= 8 and not is_placeholder_title(title):
            return title, max(ln.y1 for ln in group), True

    # Uniform typography: take the first plausible line.
    for ln in lines:
        title = _finish_title([ln], vocab)
        if 8 <= len(title) <= 200 and not is_placeholder_title(title):
            return title, ln.y1, False
    return "", 0.0, False


def _finish_title(group: list[_Line], vocab: set[str]) -> str:
    title = _join_lines([_span_text_without_superscripts(ln, "") for ln in group], vocab)
    return re.sub(r"[\s*†‡§¶∗]+$", "", title).strip()[:300]


def _looks_like_name(candidate: str) -> bool:
    if not 4 <= len(candidate) <= 48 or re.search(r"[\d@/:;()]|www\.", candidate):
        return False
    if _AFFILIATION_RE.search(candidate):
        return False
    tokens = candidate.split()
    if not 2 <= len(tokens) <= 6:
        return False
    for token in tokens:
        if token.lower() in _NAME_PARTICLES:
            continue
        if not token[0].isupper():
            return False
    return True


def _split_names(text: str) -> list[str]:
    cleaned = re.sub(r"[*†‡§¶∗✉]|\b\d+\b|(?<=[^\W\d_])\d+", " ", text)
    parts = re.split(r"\s*(?:,|;|&|\band\b)\s*", cleaned)
    return [re.sub(r"\s+", " ", p).strip(" .") for p in parts if p.strip(" .")]


def _layout_authors(layout: _Layout, title_bottom: float) -> list[str]:
    if not layout.heights:
        return []
    lines = sorted(
        (ln for ln in layout.lines if ln.page == 0 and ln.horizontal and not ln.noise),
        key=lambda item: (item.y0, item.x0),
    )
    end = layout.heights[0] * 0.55
    for ln in lines:
        if ln.y0 > title_bottom and re.match(
            r"(abstract\b|(?:1|I)\.?\s*introduction)", ln.text.strip(), re.I
        ):
            end = ln.y0
            break
    region = [ln for ln in lines if title_bottom - 1 <= ln.y0 < end]

    # Group into per-author column segments: name line(s) followed by affiliation/email.
    segments: list[list[_Line]] = []
    for ln in region:
        center = (ln.x0 + ln.x1) / 2
        for segment in reversed(segments):
            last = segment[-1]
            if abs(center - (last.x0 + last.x1) / 2) < 45 and -2 <= ln.y0 - last.y1 < 0.8 * ln.size:
                segment.append(ln)
                break
        else:
            segments.append([ln])
    segments.sort(key=lambda seg: (round(seg[0].y0 / 15), seg[0].x0))

    authors: list[str] = []
    for segment in segments:
        for ln in segment:
            parts = _split_names(_span_text_without_superscripts(ln, ", "))
            names = [p for p in parts if _looks_like_name(p)]
            if not names or len(names) < len(parts):
                break
            authors.extend(n for n in names if n not in authors)
    return authors[:40]


def _layout_abstract(layout: _Layout, ordered: list[_Line], vocab: set[str]) -> str:
    start = -1
    for i, ln in enumerate(ordered):
        if ln.page > 1:
            break
        if _ABSTRACT_START_RE.match(ln.text):
            start = i
            break

    collected: list[str] = []
    if start >= 0:
        first = _ABSTRACT_START_RE.sub("", ordered[start].text)
        if first:
            collected.append(first)
        size: float | None = None
        page = ordered[start].page
        for ln in ordered[start + 1 :]:
            text = ln.text.strip()
            if _ABSTRACT_STOP_RE.match(text):
                break
            if size is None:
                size = ln.size
            elif ln.size < size - 0.7 or ln.size > size + 2.5:
                break
            if ln.page != page and collected and collected[-1].rstrip().endswith((".", "!", "?")):
                break
            page = ln.page
            collected.append(text)
            if sum(len(c) for c in collected) > 3500:
                break
    abstract = _join_lines(collected, vocab)
    if len(abstract) >= 40:
        return abstract[:3000]

    # No explicit heading: first substantial prose block of page 1, never front matter.
    blocks: dict[int, list[str]] = defaultdict(list)
    for ln in layout.lines:
        if ln.page == 0 and ln.horizontal and not ln.noise:
            blocks[ln.block].append(ln.text)
    for parts in blocks.values():
        text = _join_lines(parts, vocab)
        if (
            len(text) >= 250
            and len(re.findall(r"[.!?](?:\s|$)", text)) >= 2
            and "@" not in text
            and not _NOT_TITLE_RE.search(text)
            and len(_AFFILIATION_RE.findall(text[:250])) < 3
        ):
            return text[:1500]
    return ""


def _layout_references(ordered: list[_Line], vocab: set[str]) -> list[dict[str, Any]]:
    start = -1
    for i, ln in enumerate(ordered):
        if _REF_HEADING_RE.match(ln.text.strip()):
            start = i
    if start < 0:
        return []

    marker: re.Pattern[str] | None = None
    size = 0.0
    number = 0
    parts: list[str] = []
    refs: list[dict[str, Any]] = []

    def flush() -> None:
        if parts and len(refs) < 300:
            raw = _join_lines(parts, vocab)
            if raw:
                refs.append({"number": number, "raw": raw[:900]})

    for ln in ordered[start + 1 :]:
        text = ln.text.strip()
        if marker is None:
            for pattern in (r"^\[(\d{1,3})\]\s*(.*)$", r"^(\d{1,3})\.(?:\s+(.*))?$"):
                if re.match(pattern, text):
                    marker = re.compile(pattern)
                    size = ln.size
                    break
            if marker is None:
                continue
        match = marker.match(text)
        if match and (number == 0 or number < int(match.group(1)) <= number + 3):
            flush()
            number = int(match.group(1))
            parts = [match.group(2) or ""]
            continue
        if ln.size > size + 0.8 or _REF_STOP_RE.match(text):
            break
        if ln.size < size - 1.5:
            continue  # stray footnote text
        parts.append(text)
    flush()
    return refs


def _heading_hints(layout: _Layout, ordered: list[_Line]) -> dict[int, list[str]]:
    """Numbered headings visible in the layout, so the Markdown pass cannot drop them."""
    body = _body_size(layout)
    hints: dict[int, list[str]] = defaultdict(list)
    for ln in ordered:
        text = ln.text.strip()
        if (
            (ln.styled or ln.size > body * 1.1)
            and ln.size >= body - 0.3
            and len(text) <= 100
            and not text.endswith((".", ",", ";", ":"))
            and re.match(r"^\d{1,2}(?:\.\d{1,2}){0,3}\.?\s+[A-Z]", text)
            and len(text.split()) <= 14
        ):
            hints[ln.page + 1].append(text)
        elif (
            # IEEE italic subsections: "A. Sizing criteria", "2) Normal Period Filtering"
            len(text) <= 100
            and not text.endswith((".", ",", ";", ":"))
            and re.match(r"^(?:[A-H]\.|\d\))\s+[A-Z]", text)
            and any("Ital" in span["font"] for span in ln.spans)
        ):
            hints[ln.page + 1].append(text)
    return hints


# ---------------------------------------------------------------------------
# Markdown & sections
# ---------------------------------------------------------------------------
def _page_markdown(doc: pymupdf.Document, layout: _Layout) -> list[ParsedPage]:
    """Strips layout noise in memory (the file on disk is untouched), then renders Markdown."""
    rects: dict[int, list[tuple[float, float, float, float]]] = defaultdict(list)
    for ln in layout.lines:
        if ln.noise:
            rects[ln.page].append((ln.x0, ln.y0 + 0.5, ln.x1, ln.y1 - 0.5))
    for page_index, page_rects in rects.items():
        page = doc[page_index]
        for rect in page_rects:
            page.add_redact_annot(pymupdf.Rect(rect))
        page.apply_redactions(images=0, graphics=0)

    md_pages: list[str] | None = None
    try:
        import pymupdf4llm

        try:
            chunks = pymupdf4llm.to_markdown(doc, page_chunks=True, use_ocr=False)
        except TypeError:
            chunks = pymupdf4llm.to_markdown(doc, page_chunks=True)
        if isinstance(chunks, list) and len(chunks) == len(doc):
            md_pages = [str(c.get("text", "")) for c in chunks]
    except Exception as exc:
        logger.warning("Markdown extraction failed, using plain text: %s", exc)

    pages: list[ParsedPage] = []
    for i, page in enumerate(doc):
        raw_text = _clean_text(page.get_text("text") or "")
        md_text = md_pages[i] if md_pages is not None else raw_text
        md_text = re.sub(r"<!--.*?-->", "", _clean_text(md_text), flags=re.S)
        md_text = clean_extracted_text(md_text)
        pages.append(ParsedPage(page_number=i + 1, markdown=md_text.strip(), text=raw_text.strip()))
    return pages


def read_page_texts(pdf_path: Path) -> list[tuple[int, str]]:
    """Plain text of every page, numbered from 1."""
    with pymupdf.open(pdf_path) as doc:
        return [(i, _clean_text(page.get_text("text") or "")) for i, page in enumerate(doc, start=1)]


def _apply_heading_hints(markdown: str, hints: list[str]) -> str:
    for hint in sorted(hints, key=len, reverse=True):
        tokens = [re.escape(t) for t in hint.split()]
        pattern = r"(?m)(?:^#{1,6}[ \t]*)?[*_]*" + r"[\s*_]+".join(tokens) + r"[*_]*"
        markdown = re.sub(pattern, lambda _m, h=hint: f"\n\n### {h}\n\n", markdown, count=1)
    return re.sub(
        r"(?m)(?<!#)(?<!# )\*\*[ \t]*(References|Acknowledge?ments?)[ \t]*\*\*[ \t]*",
        r"\n\n## \1\n\n",
        markdown,
    )


def _clean_heading(raw: str) -> str:
    cleaned = re.sub(r"<sup>.*?</sup>|<[^>]+>", "", raw)
    cleaned = re.sub(r"[*_`#]+", "", cleaned)
    return re.sub(r"\s+", " ", cleaned).strip(" †‡∗")


def _heading_level(title: str, default: int) -> int:
    numbered = re.match(r"^(\d+(?:\.\d+)*)\.?\s", title)
    if numbered:
        return min(numbered.group(1).count(".") + 1, 3)
    if re.match(r"^[IVX]+\.\s", title):
        return 1
    if re.match(r"^[A-H]\.\s", title):
        return 2
    if re.match(r"^\d\)\s", title):
        return 3
    return min(default, 3)


def _extract_sections(
    pages: list[ParsedPage], hints: dict[int, list[str]]
) -> list[dict[str, Any]]:
    sections: list[dict[str, Any]] = []
    current = {"title": "Overview & Abstract", "level": 1, "page_start": 1, "page_end": 1}
    current_lines: list[str] = []

    def flush() -> None:
        body = re.sub(r"\n{3,}", "\n\n", "\n".join(current_lines)).strip()
        sections.append({**current, "content": body})
        current_lines.clear()

    def start(title: str, level: int, page_number: int) -> None:
        flush()
        current.update(
            title=title,
            level=_heading_level(title, level),
            page_start=page_number,
            page_end=page_number,
        )

    for page in pages:
        markdown = _apply_heading_hints(page.markdown, hints.get(page.page_number, []))
        for line in markdown.splitlines():
            stripped = line.strip()
            if not stripped:
                current_lines.append("")
                continue

            m_head = HEADING_RE.match(stripped)
            if m_head:
                title = _clean_heading(m_head.group(2))
                if title and len(title) <= 120:
                    start(title, len(m_head.group(1)), page.page_number)
                    continue

            plain = _clean_heading(stripped)
            if plain.lower() in KNOWN_SECTIONS:
                start(plain.title(), 1, page.page_number)
                continue

            m_num = NUM_HEADING_RE.match(stripped)
            if m_num and len(plain.split()) <= 10 and not stripped.endswith("."):
                start(_clean_heading(m_num.group(1)), 1, page.page_number)
                continue

            current["page_end"] = page.page_number
            current_lines.append(line)

    flush()
    return sections


def _finalize_sections(
    sections: list[dict[str, Any]],
    *,
    abstract: str,
    references: list[dict[str, Any]],
    pages: list[ParsedPage],
) -> list[dict[str, Any]]:
    def is_abstract(sec: dict[str, Any]) -> bool:
        return sec["title"].lower().startswith("abstract")

    def is_intro(sec: dict[str, Any]) -> bool:
        return bool(re.match(r"^(?:(?:1|I)\.?\s*)?introduction$", sec["title"], re.I))

    anchor = next(
        (i for i, s in enumerate(sections) if s["page_start"] <= 2 and (is_abstract(s) or is_intro(s))),
        None,
    )
    if anchor is not None:
        # Everything before the abstract/introduction is title, authors and affiliations.
        sections = sections[anchor:]
        if abstract:
            if is_abstract(sections[0]):
                sections[0].update(title="Abstract", level=1, content=abstract)
            else:
                sections.insert(
                    0,
                    {"title": "Abstract", "level": 1, "page_start": 1, "page_end": 1, "content": abstract},
                )

    if references:
        listing = "\n\n".join(f"[{r['number']}] {r['raw']}" for r in references)
        target = next((s for s in sections if _REF_HEADING_RE.match(s["title"])), None)
        if target:
            target.update(title="References", level=1, content=listing)
        else:
            sections.append(
                {
                    "title": "References",
                    "level": 1,
                    "page_start": len(pages),
                    "page_end": len(pages),
                    "content": listing,
                }
            )

    sections = [s for s in sections if s["content"].strip()]
    if not sections and pages:
        sections = [
            {
                "title": "Document Content",
                "level": 1,
                "page_start": 1,
                "page_end": len(pages),
                "content": "\n\n".join(p.markdown for p in pages),
            }
        ]
    return [{"section_key": f"sec-{i}", **s} for i, s in enumerate(sections, start=1)]


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------
def _meta_authors(meta: dict[str, Any]) -> list[str]:
    raw = _clean_text(str(meta.get("author") or "")).strip()
    names = [a.strip() for a in re.split(r";|,|\band\b", raw) if a.strip()]
    return [n for n in names if n.lower() not in _PLACEHOLDER_AUTHORS and len(n) > 2]


def _guess_year(arxiv_id: str, page1: str, meta: dict[str, Any]) -> int | None:
    if arxiv_id:
        return 2000 + int(arxiv_id[:2])
    stated = re.search(
        r"(?:©|copyright\s*(?:\(c\))?|proc\.|proceedings[^\n]{0,60}?)\s*((?:19|20)\d{2})", page1, re.I
    )
    if stated:
        return int(stated.group(1))
    created = re.match(r"(?:D:)?((?:19|20)\d{2})", str(meta.get("creationDate") or ""))
    if created:
        return int(created.group(1))
    found = re.search(r"\b(19\d{2}|20[0-4]\d)\b", page1[:2000])
    return int(found.group(1)) if found else None


def _before_references(text: str) -> str:
    match = re.search(r"(?im)^\s*(references|bibliography)\s*$", text)
    return text[: match.start()] if match else text


def parse_pdf(pdf_path: Path) -> ParsedDocument:
    pdf_path = Path(pdf_path)
    with PYMUPDF_LOCK, pymupdf.open(str(pdf_path)) as doc:
        meta = doc.metadata or {}
        head_text = [_clean_text(doc[i].get_text("text") or "") for i in range(min(2, len(doc)))]
        layout = _read_layout(doc)
        ordered = _reading_order(layout)
        pages = _page_markdown(doc, layout)

    vocab = _build_vocab([ln.text for ln in ordered])
    page1 = head_text[0] if head_text else ""
    identifiers = _before_references("\n".join(head_text))

    doi = find_doi(identifiers)
    stamp = next(
        (m for ln in layout.lines if not ln.horizontal and (m := ARXIV_RE.search(ln.text))), None
    )
    arxiv_match = stamp or ARXIV_RE.search(identifiers)
    arxiv_id = arxiv_match.group(1) if arxiv_match else ""
    if not arxiv_id:
        named = re.match(r"^(\d{4}\.\d{4,5}(?:v\d+)?)$", pdf_path.stem)
        arxiv_id = named.group(1) if named else ""

    title, title_bottom, headline = _layout_title(layout, vocab)
    meta_title = re.sub(r"\s+", " ", _clean_text(str(meta.get("title") or ""))).strip()
    if not headline and len(meta_title) >= 8 and not is_placeholder_title(meta_title):
        title = meta_title
    if not title:
        title = pdf_path.stem.replace("_", " ").replace("-", " ").title()

    layout_authors = _layout_authors(layout, title_bottom) if title_bottom else []
    meta_authors = _meta_authors(meta)
    authors = layout_authors if len(layout_authors) >= max(1, len(meta_authors)) else meta_authors

    abstract = _layout_abstract(layout, ordered, vocab)
    references = _layout_references(ordered, vocab)
    sections = _finalize_sections(
        _extract_sections(pages, _heading_hints(layout, ordered)),
        abstract=abstract,
        references=references,
        pages=pages,
    )
    full_markdown = "\n\n".join(f"<!-- Page {p.page_number} -->\n{p.markdown}" for p in pages)

    return ParsedDocument(
        title=title,
        authors=authors,
        year=_guess_year(arxiv_id, page1, meta),
        doi=doi,
        arxiv_id=arxiv_id,
        abstract=abstract,
        page_count=len(pages),
        full_markdown=full_markdown,
        pages=pages,
        sections=sections,
        references=references,
    )


def extract_references(pdf_path: Path) -> list[dict[str, Any]]:
    """References only (no Markdown rendering); used to backfill papers parsed before."""
    with PYMUPDF_LOCK, pymupdf.open(str(pdf_path)) as doc:
        ordered = _reading_order(_read_layout(doc))
    return _layout_references(ordered, _build_vocab([ln.text for ln in ordered]))
