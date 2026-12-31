"""Finds which PDF page a passage or a quote really comes from."""

from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass

_PROBE = 36  # letters and digits; long enough to be unique in a paper


def _fold(text: str) -> tuple[str, list[int]]:
    """Letters and digits only, lowercase and unaccented, with the offset of each in ``text``.

    Markdown, hyphenation, ligatures and line breaks differ between the page text and the stored
    passage; none of them survive this.
    """
    out: list[str] = []
    offsets: list[int] = []
    for i, ch in enumerate(text):
        if ch.isascii():
            if ch.isalnum():
                out.append(ch.lower())
                offsets.append(i)
            continue
        for part in unicodedata.normalize("NFKD", ch):
            if part.isalnum():
                out.append(part.lower())
                offsets.append(i)
    return "".join(out), offsets


@dataclass(frozen=True)
class QuoteMatch:
    page_number: int
    #: The passage as the PDF prints it, which may differ in spacing or hyphens from the request.
    text: str
    exact: bool


class PageIndex:
    """The text of a PDF, searchable by passage."""

    def __init__(self, pages: list[tuple[int, str]]) -> None:
        self.numbers = [n for n, _ in pages]
        self._raw = [t for _, t in pages]
        folded = [_fold(t) for t in self._raw]
        self._offsets = [o for _, o in folded]
        self._starts: list[int] = []
        total = 0
        for text, _ in folded:
            self._starts.append(total)
            total += len(text)
        self._text = "".join(t for t, _ in folded)  # joined: passages may cross a page break

    def __bool__(self) -> bool:
        return bool(self._text)

    def _page_at(self, position: int) -> int:
        return max(0, bisect_right(self._starts, position) - 1)

    def _find(self, needle: str, lo: int | None, hi: int | None) -> int:
        start, end = 0, len(self._text)
        if lo is not None:
            idx = next((i for i, n in enumerate(self.numbers) if n >= lo), 0)
            start = self._starts[idx] if self._starts else 0
        if hi is not None:
            idx = next((i for i, n in enumerate(self.numbers) if n > hi), None)
            end = self._starts[idx] if idx is not None else end
        return self._text.find(needle, start, end)

    def locate(self, passage: str, page_start: int, page_end: int) -> tuple[int, int] | None:
        """First and last page of a passage, looked up near its section first."""
        text, _ = _fold(passage)
        if len(text) < 12:
            return None
        step = max(_PROBE, len(text) // 12)
        probes = [text[i : i + _PROBE] for i in range(0, max(1, len(text) - _PROBE + 1), step)]
        probes.append(text[-_PROBE:])
        for lo, hi in ((page_start, page_end), (page_start - 1, page_end + 1), (None, None)):
            found = [(self._find(probe, lo, hi), len(probe)) for probe in probes]
            hits = [at for at, _ in found if at >= 0]
            # A lone match among many probes is a repeated phrase, not the passage.
            if hits and len(hits) >= max(1, len(probes) // 4):
                pages = sorted(self._page_at(h) for h in hits)
                first = pages[0]
                if len(pages) > 4 and pages.count(first) == 1:
                    first = pages[1]
                # The closing words tell where it ends; a repeated phrase may sit further on.
                tail, size = found[-1]
                last = self._page_at(tail + size - 1) if tail >= 0 else pages[-1]
                last = last if first <= last <= pages[-1] + 1 else pages[-1]
                return self.numbers[first], self.numbers[last]
        return None

    def find_quote(self, quote: str) -> QuoteMatch | None:
        """The quote as printed, or None. ``...`` and ``[...]`` may stand for omitted words."""
        parts = [p for p in re.split(r"\s*(?:\[\s*(?:\.{3}|…)\s*\]|\.{3}|…)\s*", quote) if p.strip()]
        folded = [f for f in (_fold(p)[0] for p in parts) if f]
        if not folded or sum(map(len, folded)) < 12:
            return None
        cursor = 0
        first = last = -1
        for i, needle in enumerate(folded):
            at = self._text.find(needle, cursor)
            if at < 0 or (i and at - cursor > 1500):
                return None
            first = at if first < 0 else first
            cursor = last = at + len(needle)
        printed = self._printed(first, last)
        plain = " ".join(quote.split())
        return QuoteMatch(self.numbers[self._page_at(first)], printed, plain in printed)

    def _printed(self, start: int, end: int) -> str:
        a, b = self._page_at(start), self._page_at(end - 1)
        chunks: list[str] = []
        for page in range(a, b + 1):
            offsets = self._offsets[page]
            if not offsets:
                continue
            base = self._starts[page]
            lo = offsets[max(0, start - base)]
            hi = offsets[min(len(offsets), end - base) - 1] + 1
            raw = self._raw[page]
            if page == b:  # keep the closing punctuation
                while hi < len(raw) and raw[hi] in ".,;:!?)]}%\"'”’":
                    hi += 1
            chunks.append(raw[lo:hi])
        text = re.sub(r"(\w)[-\u00ad]\n(\w)", r"\1\2", "\n".join(chunks))
        return " ".join(text.split())
