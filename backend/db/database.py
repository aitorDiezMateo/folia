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

-- Passages for search (full text in chunks_fts, vectors in chunk_vectors)
CREATE TABLE IF NOT EXISTS chunks (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    page_number INTEGER DEFAULT 1,
    page_end INTEGER DEFAULT 0,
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

-- Scoped bearer tokens for external agents (only SHA-256 hash stored)
CREATE TABLE IF NOT EXISTS agent_tokens (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    token_prefix TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    scopes_json TEXT NOT NULL,
    daily_budget_usd REAL DEFAULT 2.0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    last_used_at DATETIME,
    revoked_at DATETIME
);

-- Audit trail of agent actions for human review
CREATE TABLE IF NOT EXISTS agent_audit_log (
    id TEXT PRIMARY KEY,
    actor_type TEXT NOT NULL,
    actor_name TEXT NOT NULL,
    run_id TEXT DEFAULT '',
    action TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    payload_json TEXT DEFAULT '{}',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Headless autonomous agent runs
CREATE TABLE IF NOT EXISTS agent_runs (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    goal TEXT NOT NULL,
    project_id TEXT DEFAULT '',
    paper_id TEXT DEFAULT '',
    actor_name TEXT DEFAULT 'folia-agent',
    status TEXT NOT NULL DEFAULT 'queued',
    requires_approval BOOLEAN DEFAULT 0,
    approval_prompt TEXT DEFAULT '',
    budget_usd_limit REAL DEFAULT 1.0,
    budget_usd_spent REAL DEFAULT 0.0,
    params_json TEXT DEFAULT '{}',
    checkpoint_json TEXT DEFAULT '{}',
    result_json TEXT DEFAULT '{}',
    error_message TEXT DEFAULT '',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    started_at DATETIME,
    finished_at DATETIME,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Ordered progress events emitted by autonomous runs (SSE stream backing store)
CREATE TABLE IF NOT EXISTS agent_events (
    id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES agent_runs(id) ON DELETE CASCADE,
    seq INTEGER NOT NULL,
    event_type TEXT NOT NULL,
    message TEXT DEFAULT '',
    data_json TEXT DEFAULT '{}',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Scheduled literature watchers per project
CREATE TABLE IF NOT EXISTS literature_watchers (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    query TEXT NOT NULL,
    sources_json TEXT DEFAULT '["openalex","semantic_scholar","arxiv"]',
    seed_paper_id TEXT DEFAULT '',
    interval_hours INTEGER DEFAULT 168,
    enabled BOOLEAN DEFAULT 1,
    auto_import BOOLEAN DEFAULT 0,
    last_run_at DATETIME,
    last_result_json TEXT DEFAULT '{}',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Plain text of every PDF page: locates passages and checks literal quotes
CREATE TABLE IF NOT EXISTS paper_pages (
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    page_number INTEGER NOT NULL,
    text TEXT NOT NULL,
    PRIMARY KEY (paper_id, page_number)
);

-- Passage vectors, tagged with the model that made them
CREATE TABLE IF NOT EXISTS chunk_vectors (
    chunk_id TEXT PRIMARY KEY REFERENCES chunks(id) ON DELETE CASCADE,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    embedding BLOB NOT NULL,
    dim INTEGER NOT NULL,
    model TEXT NOT NULL DEFAULT ''
);

-- Changes on every vector write, so an in-memory copy knows when it is stale
CREATE TABLE IF NOT EXISTS index_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    version INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO index_state (id, version) VALUES (1, 0);
CREATE TRIGGER IF NOT EXISTS trg_vectors_insert AFTER INSERT ON chunk_vectors
BEGIN UPDATE index_state SET version = version + 1 WHERE id = 1; END;
CREATE TRIGGER IF NOT EXISTS trg_vectors_delete AFTER DELETE ON chunk_vectors
BEGIN UPDATE index_state SET version = version + 1 WHERE id = 1; END;

-- What the reader shows right now, for connected agents
CREATE TABLE IF NOT EXISTS reading_context (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    payload_json TEXT NOT NULL,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Retractions, corrections and new versions of papers in the library
CREATE TABLE IF NOT EXISTS paper_alerts (
    id TEXT PRIMARY KEY,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,
    ref TEXT NOT NULL DEFAULT '',
    detail_json TEXT NOT NULL DEFAULT '{}',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    dismissed_at DATETIME,
    UNIQUE (paper_id, kind, ref)
);

-- Review log: every search of a review, repeatable, and why each paper is in or out
CREATE TABLE IF NOT EXISTS review_searches (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    query TEXT NOT NULL,
    params_json TEXT NOT NULL DEFAULT '{}',
    sources_json TEXT NOT NULL DEFAULT '{}',
    results_json TEXT NOT NULL DEFAULT '[]',
    new_count INTEGER NOT NULL DEFAULT 0,
    repeats TEXT DEFAULT '',
    created_by TEXT DEFAULT 'human',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS review_decisions (
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    work_key TEXT NOT NULL,
    title TEXT NOT NULL,
    year INTEGER,
    identifier TEXT DEFAULT '',
    decision TEXT NOT NULL,
    reason TEXT NOT NULL DEFAULT '',
    stage TEXT NOT NULL DEFAULT 'abstract',
    created_by TEXT DEFAULT 'human',
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (project_id, work_key)
);

-- Extraction tables: one row per paper, a literal quote behind every value
CREATE TABLE IF NOT EXISTS extraction_tables (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    columns_json TEXT NOT NULL,
    paper_ids_json TEXT NOT NULL,
    created_by TEXT DEFAULT 'human',
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS extraction_cells (
    table_id TEXT NOT NULL REFERENCES extraction_tables(id) ON DELETE CASCADE,
    paper_id TEXT NOT NULL REFERENCES papers(id) ON DELETE CASCADE,
    column_key TEXT NOT NULL,
    value TEXT NOT NULL,
    quote TEXT NOT NULL DEFAULT '',
    page_number INTEGER,
    status TEXT NOT NULL,
    created_by TEXT DEFAULT 'human',
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (table_id, paper_id, column_key)
);

CREATE INDEX IF NOT EXISTS idx_paper_alerts_paper ON paper_alerts(paper_id);
CREATE INDEX IF NOT EXISTS idx_review_searches_project ON review_searches(project_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_extraction_tables_project ON extraction_tables(project_id, updated_at DESC);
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
CREATE INDEX IF NOT EXISTS idx_agent_runs_status ON agent_runs(status, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_agent_events_run ON agent_events(run_id, seq ASC);
CREATE INDEX IF NOT EXISTS idx_agent_audit_created ON agent_audit_log(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_literature_watchers_project ON literature_watchers(project_id, created_at DESC);
"""

# Full-text index. Porter stemming matches "routes" with "routing"; accents are ignored.
FTS_SQL = """
CREATE VIRTUAL TABLE chunks_fts USING fts5(
    chunk_id UNINDEXED,
    paper_id UNINDEXED,
    paper_title,
    section_title,
    content,
    tokenize='porter unicode61 remove_diacritics 2'
)
"""

#: Raise when passages must be rebuilt (splitting, page mapping, passage header).
INDEX_VERSION = 2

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
        "provider": "local",
        "model": "embeddinggemma-2",
    },
    "academic_search": {
        "openalex": {"api_key": ""},
        "semantic_scholar": {"api_key": ""},
        "crossref_email": "",
        "unpaywall_enabled": True,
    },
    "check_paper_updates": True,
    "agent_security": {
        "require_token_for_mcp": True,
        "require_token_for_a2a": True,
        "local_agent_scopes": ["read", "discover", "write"],
        "share_reading_context": True,
        "default_run_budget_usd": 1.0,
        "daily_agent_budget_usd": 5.0,
    },
}


class Database:
    def __init__(self, db_path: Path | None = None) -> None:
        self.db_path = db_path or settings.db_path
        self._lock = threading.RLock()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA journal_mode = WAL;")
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
            migrations: tuple[tuple[str, tuple[tuple[str, str], ...]], ...] = (
                (
                    "papers",
                    (
                        ("references_json", "TEXT DEFAULT ''"),
                        ("index_version", "INTEGER DEFAULT 0"),
                        ("checked_at", "DATETIME"),
                        ("created_by", "TEXT DEFAULT 'human'"),
                        ("run_id", "TEXT DEFAULT ''"),
                    ),
                ),
                ("agent_runs", (("scopes_json", "TEXT DEFAULT ''"),)),
                ("chunks", (("page_end", "INTEGER DEFAULT 0"),)),
                ("chunk_vectors", (("model", "TEXT NOT NULL DEFAULT ''"),)),
                (
                    "llm_usage",
                    (
                        ("actor_type", "TEXT DEFAULT 'human'"),
                        ("actor_name", "TEXT DEFAULT ''"),
                        ("run_id", "TEXT DEFAULT ''"),
                    ),
                ),
                (
                    "living_blocks",
                    (
                        ("created_by", "TEXT DEFAULT 'human'"),
                        ("run_id", "TEXT DEFAULT ''"),
                        ("review_status", "TEXT DEFAULT 'accepted'"),
                    ),
                ),
                (
                    "studio_artifacts",
                    (
                        ("created_by", "TEXT DEFAULT 'human'"),
                        ("run_id", "TEXT DEFAULT ''"),
                        ("review_status", "TEXT DEFAULT 'accepted'"),
                    ),
                ),
            )
            for table, cols in migrations:
                existing_cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
                for col_name, col_def in cols:
                    if col_name not in existing_cols:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def}")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_llm_usage_actor ON llm_usage(actor_type, created_at DESC)"
            )
            self._upgrade_from_v1(conn)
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


    @staticmethod
    def _upgrade_from_v1(conn: sqlite3.Connection) -> None:
        """Moves libraries made by version 1 to the current search format and settings."""
        # Vectors without a model name came from word hashing, which ranked worse than full text.
        conn.execute("DELETE FROM chunk_vectors WHERE model = ''")
        row = conn.execute("SELECT sql FROM sqlite_master WHERE name = 'chunks_fts'").fetchone()
        if row is None or "porter" not in row["sql"]:
            conn.execute("DROP TABLE IF EXISTS chunks_fts")
            conn.execute(FTS_SQL)
            conn.execute(
                """
                INSERT INTO chunks_fts (chunk_id, paper_id, paper_title, section_title, content)
                SELECT c.id, c.paper_id, p.title, c.section_title, c.content
                FROM chunks c JOIN papers p ON p.id = c.paper_id
                """
            )
        stored = conn.execute("SELECT value_json FROM app_settings WHERE key = 'embeddings'").fetchone()
        if stored and json.loads(stored["value_json"] or "{}").get("provider") == "local_hash":
            conn.execute(
                "UPDATE app_settings SET value_json = ? WHERE key = 'embeddings'",
                (json.dumps(DEFAULT_SETTINGS["embeddings"]),),
            )
        # Version 1 wrote "no token needed" into every database as its default, so nobody chose it.
        # Settings saved by version 2 carry `local_agent_scopes`, and what they say about tokens stands.
        stored = conn.execute("SELECT value_json FROM app_settings WHERE key = 'agent_security'").fetchone()
        security = json.loads(stored["value_json"] or "{}") if stored else {}
        if stored and "local_agent_scopes" not in security:
            defaults = DEFAULT_SETTINGS["agent_security"]
            security = {
                **defaults,
                **security,
                "require_token_for_mcp": defaults["require_token_for_mcp"],
                "require_token_for_a2a": defaults["require_token_for_a2a"],
            }
            conn.execute(
                "UPDATE app_settings SET value_json = ? WHERE key = 'agent_security'", (json.dumps(security),)
            )


_db_instance: Database | None = None


def get_db() -> Database:
    global _db_instance
    if _db_instance is None:
        settings.ensure_dirs()
        _db_instance = Database(settings.db_path)
    return _db_instance


def set_db(db: Database) -> None:
    global _db_instance
    _db_instance = db
