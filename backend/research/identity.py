"""Compares bibliographic records that come from different places."""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher
from typing import Any

from backend.discover.merger import normalize_arxiv_id, normalize_doi


def fold(text: str) -> str:
    """Lowercase words without accents, markup or punctuation."""
    text = re.sub(r"<[^>]+>|\$[^$]*\$|\\[a-zA-Z]+", " ", text or "")
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", plain.lower()).strip()


def title_similarity(left: str, right: str) -> float:
    a, b = fold(left), fold(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    short, long = sorted((a, b), key=len)
    # "Title" against "Title: a subtitle" is the same paper.
    if len(short) >= 20 and long.startswith(short + " "):
        return 0.95
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def surname(author: str) -> str:
    author = author.strip()
    if "," in author:
        return fold(author.split(",", 1)[0])
    words = fold(author).split()
    return words[-1] if words else ""


def shares_author(given: list[str], found: list[str]) -> bool:
    """The first author appears in the record. Particles and order vary, so words are compared."""
    if not given or not found:
        return True
    words = set(surname(given[0]).split())
    pool = {w for name in found for w in fold(name).split()}
    return bool(words & pool)


def work_key(item: dict[str, Any]) -> str:
    """One key per work, whichever source describes it."""
    if doi := normalize_doi(item.get("doi")):
        if match := re.match(r"10\.48550/arxiv\.(.+)", doi, re.IGNORECASE):
            return f"arxiv:{normalize_arxiv_id(match.group(1))}"
        return f"doi:{doi}"
    if arxiv_id := normalize_arxiv_id(item.get("arxiv_id")):
        return f"arxiv:{arxiv_id}"
    title = fold(str(item.get("title") or ""))
    return f"title:{title[:200]}" if title else ""
