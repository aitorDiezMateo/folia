"""
Figure extraction: find "Figure N" captions and render the graphic region above each one.

Works for raster images and vector plots in single-column, two-column and wide-margin layouts.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pymupdf

from backend.ingestion.parser import PYMUPDF_LOCK, fix_mojibake

logger = logging.getLogger(__name__)

# The delimiter after the number keeps prose such as "Fig. 3 illustrates..." out.
CAPTION_RE = re.compile(r"^\s*(?:Fig(?:ure|\.)\s*(\d+[a-zA-Z]?))\s*[:.\-–—]\s*(.*)", re.IGNORECASE)
_TABLE_CAPTION_RE = re.compile(r"^\s*(?:TABLE|Table)\s+(?:\d+|[IVXL]+)\s*(?:[:.]|$)")
_SKIP_SECTION_RE = re.compile(
    r"reference|bibliograph|acknowledg|appendix|availability|funding", re.IGNORECASE
)

_RENDER_DPI = 180
_MAX_PX_WIDTH = 1600
_PADDING = 6
_LABEL_REACH = 18
_MAX_CAPTION_CHARS = 1500

# MuPDF is not thread-safe; share the global parser lock across worker threads.
_LOCK = PYMUPDF_LOCK


@dataclass
class _Line:
    rect: pymupdf.Rect
    text: str
    size: float


@dataclass
class _Block:
    rect: pymupdf.Rect
    lines: list[_Line]


@dataclass
class _Caption:
    number: str
    text: str
    rect: pymupdf.Rect


def _text_blocks(page: pymupdf.Page, margin_numbers: list[pymupdf.Rect] | None = None) -> list[_Block]:
    """Text blocks without the manuscript line numbers some journals print in the margins."""
    width = page.rect.width
    blocks: list[_Block] = []
    for raw in page.get_text("dict")["blocks"]:
        lines: list[_Line] = []
        for line in raw.get("lines", []):
            text = "".join(span["text"] for span in line["spans"]).strip()
            rect = pymupdf.Rect(line["bbox"])
            margin = rect.x0 > width * 0.93 or rect.x1 < width * 0.08
            if not text:
                continue
            if margin and text.isdigit():
                if margin_numbers is not None:
                    margin_numbers.append(rect)
                continue
            lines.append(_Line(rect, text, max(span["size"] for span in line["spans"])))
        if lines:
            rect = pymupdf.Rect(lines[0].rect)
            for line in lines[1:]:
                rect |= line.rect
            blocks.append(_Block(rect, lines))
    return blocks


def _join_lines(lines: list[str]) -> str:
    text = ""
    for line in lines:
        if text.endswith("-") and line[:1].islower():
            text = text[:-1] + line
        else:
            text = f"{text} {line}" if text else line
    return " ".join(fix_mojibake(text).split())


def _caption_lines(first: _Line, lines: list[_Line]) -> list[_Line]:
    """The caption's first line plus its continuation, which may sit in separate text blocks."""
    found = [first]
    rect = pymupdf.Rect(first.rect)
    for line in sorted(lines, key=lambda ln: (ln.rect.y0, ln.rect.x0)):
        if line is first or line.rect.y0 < first.rect.y0 - 1:
            continue
        if min(line.rect.x1, rect.x1) <= max(line.rect.x0, rect.x0):
            continue
        if line.rect.y0 - rect.y1 > first.rect.height * 0.75:
            break
        if abs(line.size - first.size) > 0.6 or CAPTION_RE.match(line.text):
            break
        found.append(line)
        rect |= line.rect
    return found


def _find_captions(blocks: list[_Block]) -> list[_Caption]:
    every_line = [line for block in blocks for line in block.lines]
    captions: list[_Caption] = []
    for block in blocks:
        for index, line in enumerate(block.lines):
            match = CAPTION_RE.match(line.text)
            # A match deep inside a paragraph is a sentence that wrapped on "Fig. 3."; only
            # short lines (sub-figure labels) may precede a caption within its block.
            if not match or any(len(prev.text) >= 25 for prev in block.lines[:index]):
                continue
            rest = _caption_lines(line, every_line)
            rect = pymupdf.Rect(rest[0].rect)
            for other in rest[1:]:
                rect |= other.rect
            full = _join_lines([ln.text for ln in rest])
            body = CAPTION_RE.match(full)
            text = (body.group(2) if body else full).strip()[:_MAX_CAPTION_CHARS]
            captions.append(_Caption(match.group(1), text, rect))
            break
    return captions


def _is_prose(block: _Block, page_width: float) -> bool:
    """A body paragraph, as opposed to the short labels that belong to a graphic."""
    if block.rect.width < page_width * 0.33:
        return False
    chars = sum(len(line.text) for line in block.lines)
    if len(block.lines) == 1:
        return chars >= 75
    return chars / len(block.lines) >= 45


def _is_two_column(doc: pymupdf.Document, pages: list[list[_Block]]) -> bool:
    for page, blocks in zip(doc, pages, strict=True):
        mid = page.rect.width / 2
        prose = [b for b in blocks if _is_prose(b, page.rect.width)]
        left = sum(1 for b in prose if b.rect.x1 <= mid + 12)
        right = sum(1 for b in prose if b.rect.x0 >= mid - 12)
        if left >= 2 and right >= 2:
            return True
    return False


def _band(caption: pymupdf.Rect, page: pymupdf.Rect, two_column: bool) -> tuple[float, float]:
    """Horizontal range the figure of this caption may occupy."""
    mid = page.width / 2
    if two_column and caption.width <= page.width * 0.55:
        if caption.x1 <= mid + 15:
            return page.x0, mid + 6
        if caption.x0 >= mid - 15:
            return mid - 6, page.x1
    return page.x0, page.x1


def _in_band(rect: pymupdf.Rect, band: tuple[float, float]) -> bool:
    center = (rect.x0 + rect.x1) / 2
    return band[0] <= center <= band[1] and rect.width <= (band[1] - band[0]) * 1.15


def _is_white(color: Any) -> bool:
    return color is None or all(channel >= 0.99 for channel in color)


def _graphic_rects(page: pymupdf.Page) -> tuple[list[pymupdf.Rect], list[pymupdf.Rect]]:
    """
    Raster images and vector clusters, without icons or backgrounds.

    Returns ``(figures, fragments)``. Fragments are too small to be a figure but may belong to
    one, such as an axis title drawn as glyph outlines.
    """
    bounds = page.rect
    rects: list[pymupdf.Rect] = []
    fragments: list[pymupdf.Rect] = []
    for info in page.get_image_info(xrefs=True):
        rect = pymupdf.Rect(info["bbox"]) & bounds
        if rect.width < 24 or rect.height < 24:
            continue
        if rect.width * rect.height > bounds.width * bounds.height * 0.95:
            continue
        rects.append(rect)

    header, footer = bounds.height * 0.04, bounds.height * 0.96
    # White canvases of embedded plots overshoot the visible graphic, often past the caption.
    visible = [
        d
        for d in page.get_drawings()
        if not (_is_white(d.get("fill")) and _is_white(d.get("color")))
    ]
    if visible:
        for cluster in page.cluster_drawings(drawings=visible):
            rect = pymupdf.Rect(cluster) & bounds
            if rect.y1 < header or rect.y0 > footer:
                continue
            if rect.height < 12 or rect.width < 15:
                if rect.height >= 4 and rect.width >= 4:
                    fragments.append(rect)
                continue
            if rect.width * rect.height > bounds.width * bounds.height * 0.95:
                continue
            rects.append(rect)
    return rects, fragments


def _figure_bbox(
    page: pymupdf.Page,
    caption: _Caption,
    captions: list[_Caption],
    blocks: list[_Block],
    graphics: list[pymupdf.Rect],
    fragments: list[pymupdf.Rect],
    two_column: bool,
) -> pymupdf.Rect | None:
    band = _band(caption.rect, page.rect, two_column)
    cy0 = caption.rect.y0

    def overlaps_band(rect: pymupdf.Rect) -> bool:
        return min(rect.x1, band[1]) - max(rect.x0, band[0]) > 12

    # The scan upward ends at the nearest paragraph or caption above this one.
    top = page.rect.y0
    for other in captions:
        if other is not caption and other.rect.y1 <= cy0 and overlaps_band(other.rect):
            top = max(top, other.rect.y1)
    prose: list[_Block] = []
    for block in blocks:
        is_table = bool(_TABLE_CAPTION_RE.match(block.lines[0].text))
        if not is_table and not _is_prose(block, page.rect.width):
            continue
        center = (block.rect.tl + block.rect.br) / 2
        if not is_table and any(g.contains(center) for g in graphics):
            continue
        prose.append(block)
        if block.rect.y1 <= cy0 + 1 and overlaps_band(block.rect):
            top = max(top, block.rect.y1)

    bbox: pymupdf.Rect | None = None
    for rect in graphics:
        middle = (rect.y0 + rect.y1) / 2
        if rect.y0 >= cy0 - 12 or middle <= top or middle >= cy0 or not _in_band(rect, band):
            continue
        clipped = pymupdf.Rect(rect.x0, max(rect.y0, top), rect.x1, min(rect.y1, cy0 - 1))
        bbox = clipped if bbox is None else bbox | clipped
    if bbox is None:
        return None

    # Axis titles, tick labels and legends sit just outside the drawn paths.
    header = page.rect.height * 0.045
    nearby = [line.rect for block in blocks if block not in prose for line in block.lines]
    labels = [
        rect
        for rect in nearby + fragments
        if rect.y0 >= max(top - 1, header) and rect.y1 <= cy0 + 0.5 and _in_band(rect, band)
    ]
    grew = True
    while grew:
        grew = False
        reach = bbox + (-_LABEL_REACH, -_LABEL_REACH, _LABEL_REACH, _LABEL_REACH)
        for rect in list(labels):
            if reach.intersects(rect):
                bbox |= rect
                labels.remove(rect)
                grew = True

    bbox += (-_PADDING, -_PADDING, _PADDING, _PADDING)
    bbox &= page.rect
    bbox.y0 = max(bbox.y0, top)
    bbox.y1 = min(bbox.y1, cy0 - 0.5)
    if bbox.width < 70 or bbox.height < 45:
        return None
    return bbox


def _field(section: Any, name: str, default: Any = "") -> Any:
    if isinstance(section, dict):
        return section.get(name, default)
    return getattr(section, name, default)


def _section_for(sections: list[Any], number: str, page_number: int) -> str:
    """The section discussing the figure near its page, else the one covering that page."""
    if not sections:
        return ""

    def distance(section: Any) -> int:
        start = int(_field(section, "page_start", 1))
        end = int(_field(section, "page_end", start))
        return max(start - page_number, page_number - end, 0)

    mention = re.compile(
        rf"\bFig(?:ures?|s?\.)\s*{re.escape(number)}(?![0-9a-zA-Z])", re.IGNORECASE
    )
    mentioning = [
        s
        for s in sections
        if not _SKIP_SECTION_RE.search(str(_field(s, "title")))
        and len(str(_field(s, "content"))) >= 100
        and mention.search(str(_field(s, "content")))
        and distance(s) <= 2
    ]
    if mentioning:
        return str(_field(min(mentioning, key=distance), "section_key"))

    covering = [s for s in sections if distance(s) == 0]
    body = [s for s in covering if not _SKIP_SECTION_RE.search(str(_field(s, "title")))]
    if body or covering:
        # The last section starting on or before the page is the one running across it.
        return str(_field((body or covering)[-1], "section_key"))
    return str(_field(min(sections, key=distance), "section_key"))


def extract_paper_figures(
    pdf_path: Path, output_dir: Path, sections: list[Any]
) -> list[dict[str, Any]]:
    """Renders each captioned figure of the PDF to a PNG in ``output_dir`` and describes it."""
    output_dir.mkdir(parents=True, exist_ok=True)
    best: dict[str, tuple[float, _Caption, int, pymupdf.Pixmap]] = {}
    with _LOCK, pymupdf.open(pdf_path) as doc:
        margins: list[list[pymupdf.Rect]] = [[] for _ in doc]
        pages = [_text_blocks(page, margins[i]) for i, page in enumerate(doc)]
        two_column = _is_two_column(doc, pages)
        for page_number, (page, blocks) in enumerate(zip(doc, pages, strict=True), start=1):
            captions = _find_captions(blocks)
            if not captions:
                continue
            try:
                graphics, fragments = _graphic_rects(page)
                for caption in captions:
                    bbox = _figure_bbox(
                        page, caption, captions, blocks, graphics, fragments, two_column
                    )
                    if bbox is None:
                        continue
                    for number in margins[page_number - 1]:
                        # Keep a neighbouring line number out of the right-hand edge.
                        if bbox.intersects(number) and number.x0 > page.rect.width / 2:
                            bbox.x1 = min(bbox.x1, number.x0 - 1)
                    key = caption.number.lower()
                    area = bbox.width * bbox.height
                    if key in best and best[key][0] >= area:
                        continue
                    zoom = min(_RENDER_DPI / 72, _MAX_PX_WIDTH / bbox.width)
                    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=bbox, alpha=False)
                    if pix.is_unicolor:
                        continue
                    best[key] = (area, caption, page_number, pix)
            except Exception as exc:
                logger.warning("Figure extraction failed on page %s: %s", page_number, exc)

        figures: list[dict[str, Any]] = []
        for _, caption, page_number, pix in best.values():
            safe_num = re.sub(r"[^A-Za-z0-9]+", "_", caption.number)
            filename = f"fig_{safe_num}_p{page_number}.png"
            pix.save(str(output_dir / filename))
            figures.append(
                {
                    "id": f"fig-{safe_num}-p{page_number}",
                    "figure_number": caption.number,
                    "label": f"Figure {caption.number}",
                    "caption": caption.text,
                    "page_number": page_number,
                    "section_key": _section_for(sections, caption.number, page_number),
                    "image_filename": filename,
                    "width": pix.width,
                    "height": pix.height,
                }
            )

    def order(figure: dict[str, Any]) -> tuple[int, str]:
        digits = re.match(r"\d+", figure["figure_number"])
        return (int(digits.group(0)) if digits else 0, figure["figure_number"])

    return sorted(figures, key=order)
