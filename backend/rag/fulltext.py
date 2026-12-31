"""Query handling for the full-text half of search."""

from __future__ import annotations

import math
import re
import sqlite3

_EN = """a about above after again against all am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has have having
he her here hers him his how i if in into is it its itself just me more most my no nor not now of off on
once only or other our out over own same she should so some such than that the their them then there these
they this those through to too under until up very was we were what when where which while who whom why
will with would you your"""
_ES = """a al algo algunos ante antes como con contra cual cuales cuando cuál cuáles de del desde donde
dónde durante e el ella ellas ellos en entre era es esa ese eso esta este esto estos estas está están fue
fueron ha han hasta hay la las le les lo los más me mi mientras muy no nos o otra otro otros para pero por
porque qué que quien quién se ser si sí sin sobre son su sus también tan tanto te tiene tienen todo todos
tras un una uno unos unas y ya cómo"""
STOPWORDS = frozenset(_EN.split()) | frozenset(_ES.split())
_TOKEN_RE = re.compile(r"[^\W_]+")
_MAX_TERMS = 32

#: Title, section and body weights; ids are stored in the same table and never matched.
BM25 = "bm25(chunks_fts, 0, 0, 0.5, 1.0, 1.0)"


def query_terms(query: str) -> list[str]:
    tokens = [t for t in _TOKEN_RE.findall(query.lower()) if len(t) > 1 or t.isdigit()]
    content = [t for t in dict.fromkeys(tokens) if t not in STOPWORDS]
    return (content or list(dict.fromkeys(tokens)))[:_MAX_TERMS]


def fulltext_scores(
    conn: sqlite3.Connection, query: str, paper_ids: set[str] | None, limit: int
) -> dict[str, float]:
    """Passages matching the query, scored 0..1.

    BM25 is divided by the most this query could score: every term present, unknown ones counted
    as rare. A Spanish question over English papers matches few of its terms and so scores low,
    which leaves the ranking to the vectors without having to detect the language.
    """
    terms = query_terms(query)
    total = conn.execute("SELECT COUNT(*) FROM chunks").fetchone()[0]
    if not terms or not total:
        return {}
    ceiling = 0.0
    for term in terms:
        seen = conn.execute(
            "SELECT COUNT(*) FROM chunks_fts WHERE chunks_fts MATCH ?", (f'"{term}"',)
        ).fetchone()[0]
        ceiling += max(math.log((total - seen + 0.5) / (seen + 0.5)), 1e-6) * 2.2
    where, params = "", [" OR ".join(f'"{t}"' for t in terms)]
    if paper_ids is not None:
        where = f"AND paper_id IN ({','.join('?' for _ in paper_ids)})"
        params += list(paper_ids)
    rows = conn.execute(
        f"SELECT chunk_id, -{BM25} AS score FROM chunks_fts WHERE chunks_fts MATCH ? {where} "
        "ORDER BY score DESC LIMIT ?",
        [*params, limit],
    ).fetchall()
    return {r["chunk_id"]: min(1.0, max(float(r["score"]), 0.0) / max(ceiling, 1e-6)) for r in rows}
