from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from backend.config import settings

SCHEMA_SQL = """
-- Independent research projects
CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    bib_export_path TEXT DEFAULT '',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Topic groups within a project
CREATE TABLE IF NOT EXISTS topic_groups (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    color TEXT DEFAULT '#0A84FF',
    is_ai_generated BOOLEAN DEFAULT 0
);

-- Papers and bibliographic metadata
CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    authors_json TEXT DEFAULT '[]',
    year INTEGER,
    doi TEXT DEFAULT '',
    arxiv_id TEXT DEFAULT '',
    venue TEXT DEFAULT '',
    abstract TEXT DEFAULT '',
    csl_json TEXT DEFAULT '{}',
    file_path TEXT NOT NULL,
    status TEXT DEFAULT 'unread',
    short_summary TEXT DEFAULT '',
    quick_notes TEXT DEFAULT '',
    tags_json TEXT DEFAULT '[]',
    page_count INTEGER DEFAULT 0,
    ai_language_override TEXT DEFAULT '',
    parsed_markdown TEXT DEFAULT '',
    is_indexed BOOLEAN DEFAULT 0,
    references_json TEXT DEFAULT '',  -- '' = not extracted yet
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- N:M relationship between Papers and Topic Groups
CREATE TABLE IF NOT EXISTS paper_groups (
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    group_id TEXT NOT NULL REFERENCES topic_groups(id) ON DELETE CASCADE,
    PRIMARY KEY (paper_id, group_id)
);

-- Living Paper (Ordered list of JSON blocks per paper)
CREATE TABLE IF NOT EXISTS living_blocks (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    section_id TEXT DEFAULT '',
    order_index INTEGER NOT NULL DEFAULT 0,
    block_type TEXT NOT NULL,
    language TEXT DEFAULT 'en',
    content_json TEXT NOT NULL,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Chunks for Hybrid RAG (linked to FTS5 and sqlite-vec virtual tables)
CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    page_number INTEGER DEFAULT 1,
    section_title TEXT DEFAULT '',
    chunk_type TEXT DEFAULT 'text',
    content TEXT NOT NULL,
    embedded_text TEXT NOT NULL,
    chunk_index INTEGER NOT NULL
);

-- Parsed document sections (page-mapped outline)
CREATE TABLE IF NOT EXISTS paper_sections (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    section_key TEXT NOT NULL,
    title TEXT NOT NULL,
    level INTEGER DEFAULT 1,
    page_start INTEGER DEFAULT 1,
    page_end INTEGER DEFAULT 1,
    content TEXT NOT NULL,
    order_index INTEGER NOT NULL
);

-- PDF highlights and annotations
CREATE TABLE IF NOT EXISTS highlights (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    color TEXT DEFAULT '#FACC15',
    text TEXT NOT NULL,
    note TEXT DEFAULT '',
    rects_json TEXT DEFAULT '[]',
    category TEXT DEFAULT 'user',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Chat Q&A history per paper or topic group
CREATE TABLE IF NOT EXISTS chat_messages (
    id TEXT PRIMARY KEY,
    paper_id TEXT REFERENCES papers(id) ON DELETE CASCADE,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    scope TEXT DEFAULT 'full_paper',
    scope_ref TEXT DEFAULT '',
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    citations_json TEXT DEFAULT '[]',
    visual_json TEXT DEFAULT 'null',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Studio artifact library: every refinement is a new entry in versions_json
CREATE TABLE IF NOT EXISTS studio_artifacts (
    id TEXT PRIMARY KEY,
    paper_id TEXT REFERENCES papers(id) ON DELETE CASCADE,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    group_id TEXT DEFAULT '',
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    prompt TEXT DEFAULT '',
    scope_type TEXT DEFAULT 'paper',
    scope_ref TEXT DEFAULT '',
    language TEXT DEFAULT 'en',
    current_version INTEGER NOT NULL DEFAULT 1,
    versions_json TEXT NOT NULL,
    pinned_block_id TEXT DEFAULT '',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Application settings (theme, language, AI providers, profiles)
CREATE TABLE IF NOT EXISTS app_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Token and cost ledger (no foreign key: usage outlives a deleted paper)
CREATE TABLE IF NOT EXISTS llm_usage (
    id TEXT PRIMARY KEY,
    paper_id TEXT DEFAULT '',
    operation TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    profile TEXT DEFAULT 'balanced',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_creation_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Latest rate-limit headers seen per provider (live quota, not part of the ledger)
CREATE TABLE IF NOT EXISTS provider_rate_limits (
    provider TEXT PRIMARY KEY,
    model TEXT DEFAULT '',
    limits_json TEXT NOT NULL,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Cached academic discovery search, graph and Unpaywall responses
CREATE TABLE IF NOT EXISTS discover_cache (
    cache_key TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    expires_at DATETIME NOT NULL
);

-- Full-text lexical index (BM25 via FTS5)
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    chunk_id UNINDEXED,
    paper_id UNINDEXED,
    section_title,
    content,
    embedded_text,
    tokenize='unicode61'
);

-- Fallback vector storage table (used alongside sqlite-vec for portability)
CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_id TEXT PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL,
    dim INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_papers_project ON papers(project_id);
CREATE INDEX IF NOT EXISTS idx_topic_groups_project ON topic_groups(project_id);
CREATE INDEX IF NOT EXISTS idx_living_blocks_paper ON living_blocks(paper_id, language, order_index);
CREATE INDEX IF NOT EXISTS idx_chunks_paper ON chunks(paper_id, chunk_index);
CREATE INDEX IF NOT EXISTS idx_sections_paper ON paper_sections(paper_id, order_index);
CREATE INDEX IF NOT EXISTS idx_highlights_paper ON highlights(paper_id, page_number);
CREATE INDEX IF NOT EXISTS idx_chat_paper ON chat_messages(paper_id, created_at);
CREATE INDEX IF NOT EXISTS idx_studio_artifacts_paper ON studio_artifacts(paper_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_studio_artifacts_project ON studio_artifacts(project_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_llm_usage_created ON llm_usage(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_llm_usage_paper ON llm_usage(paper_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_discover_cache_expires ON discover_cache(expires_at);
"""

DEFAULT_SETTINGS = {
    "ui_language": "en",
    "ai_language": "en",
    "preserve_english_terms": True,
    "theme": "system",
    "token_budget_mode": "balanced",
    "monthly_budget_usd": 0.0,
    "providers": {
        "openai": {
            "enabled": False,
            "api_key": "",
            "base_url": "https://api.openai.com/v1",
            "default_model": "gpt-4o-mini",
        },
        "anthropic": {
            "enabled": False,
            "api_key": "",
            "default_model": "claude-sonnet-5-6",
        },
        "gemini": {
            "enabled": False,
            "api_key": "",
            "default_model": "gemini-2.5-flash",
        },
        "ollama": {
            "enabled": False,
            "base_url": "http://127.0.0.1:11434",
            "default_model": "llama3.2",
            "embedding_model": "nomic-embed-text",
        },
        "lmstudio": {
            "enabled": False,
            "base_url": "http://127.0.0.1:1234/v1",
            "default_model": "local-model",
        },
        "cli_claude": {
            "enabled": False,
            "command": "claude",
            "experimental": True,
        },
        "cli_gemini": {
            "enabled": False,
            "command": "gemini",
            "experimental": True,
        },
    },
    "routing": {
        "fast": {"provider": "auto", "model": ""},
        "balanced": {"provider": "auto", "model": ""},
        "frontier": {"provider": "auto", "model": ""},
    },
    "embeddings": {
        "provider": "local_hash",
        "model": "nomic-embed-text",
    },
    "academic_search": {
        "openalex": {"api_key": ""},
        "semantic_scholar": {"api_key": ""},
        "crossref_email": "",
        "unpaywall_enabled": True,
    },
}


class Database:
    def __init__(self, db_path: Path | None = None, embedding_dim: int = 384) -> None:
        self.db_path = db_path or settings.db_path
        self.embedding_dim = embedding_dim
        self.vec_available = False
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
        try:
            import sqlite_vec

            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            self.vec_available = True
        except Exception:
            self.vec_available = False
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = self._connect()
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connection() as conn:
            conn.executescript(SCHEMA_SQL)
            # Additive migrations for databases created by earlier versions.
            columns = {row["name"] for row in conn.execute("PRAGMA table_info(papers)")}
            if "references_json" not in columns:
                conn.execute("ALTER TABLE papers ADD COLUMN references_json TEXT DEFAULT ''")
            if self.vec_available:
                conn.execute(
                    f"""
                    CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(
                        chunk_id TEXT PRIMARY KEY,
                        embedding float[{self.embedding_dim}]
                    );
                    """
                )
            # Seed default settings if missing
            for key, val in DEFAULT_SETTINGS.items():
                conn.execute(
                    "INSERT OR IGNORE INTO app_settings (key, value_json) VALUES (?, ?)",
                    (key, json.dumps(val)),
                )
            # Seed initial project if workspace is empty
            count = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            if count == 0:
                proj_id = str(uuid.uuid4())
                bib_path = str(self.db_path.parent / "bib" / "general-research.bib")
                conn.execute(
                    """
                    INSERT INTO projects (id, name, description, bib_export_path)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        proj_id,
                        "General Research",
                        "Default local-first research workspace",
                        bib_path,
                    ),
                )


_db_instance: Database | None = None


def get_db() -> Database:
    global _db_instance
    if _db_instance is None:
        settings.ensure_dirs()
        _db_instance = Database(settings.db_path, settings.embedding_dim)
    return _db_instance


def set_db(db: Database) -> None:
    global _db_instance
    _db_instance = db
