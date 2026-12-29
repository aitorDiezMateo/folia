# MCP Server & Technical Architecture

This guide covers Folia's technical stack, storage layout, Hybrid RAG pipeline, REST API groups, and how to connect external AI clients through Folia's **local MCP server**.

---

## System Architecture

```text
folia/
├── src/                        # React 19 + TypeScript + Tailwind v4 + Zustand + i18next
│   ├── components/
│   │   ├── common/             # Modals, Settings, CommandPalette, MarkdownRenderer, UsagePanel
│   │   ├── copilot/            # CopilotPanel, Studio 2.0, FlowCanvas, ResultChart, Artifact*
│   │   ├── discover/           # DiscoverView, DiscoverResultRow
│   │   ├── library/            # LibraryView, MultiPaperStudioModal
│   │   └── reader/             # ReaderWorkspace, LivingPaperView, PdfViewer, PaperFigures
│   ├── locales/                # en.json & es.json (full parity)
│   ├── services/               # api.ts, paper.ts, studio.ts, usage.ts, exportArtifact.ts
│   ├── stores/                 # useFoliaStore.ts
│   └── types/                  # folia.ts
├── backend/                    # Python 3.12 + FastAPI sidecar
│   ├── api/routes.py           # REST & SSE streaming endpoints
│   ├── db/                     # SQLite schema, models, repositories
│   ├── discover/               # clients.py, merger.py, service.py
│   ├── ingestion/              # parser.py, figures.py, chunker.py, metadata.py, bibtex.py
│   ├── llm/                    # providers.py (routing, caching, limits) & generators.py
│   ├── mcp/server.py           # Local stdio MCP server
│   ├── rag/                    # embeddings.py & engine.py (sqlite-vec + FTS5 RRF)
│   └── tests/                  # Offline pytest suite (136 tests)
└── src-tauri/                  # Tauri v2 desktop shell
```

---

## SQLite Storage Schema (`.folia/folia.db`)

All state lives in one WAL-mode SQLite file:

| Table | Purpose |
|---|---|
| `projects`, `topic_groups`, `paper_groups` | Multi-project organization and N:M topic clustering |
| `papers`, `paper_sections` | Bibliographic metadata, parsed Markdown, section outline, extracted references JSON |
| `living_blocks` | Cached bilingual Living Paper blocks, user notes, pinned Q&A, pinned artifacts |
| `highlights` | Normalized PDF highlight coordinates, colors, and notes |
| `chunks`, `chunks_fts`, `chunk_vectors`, `vec_chunks` | Hybrid RAG storage (FTS5 BM25 + `sqlite-vec` / blob vectors) |
| `chat_messages` | Paper and topic-group Copilot history |
| `studio_artifacts` | Versioned Studio 2.0 artifacts and multi-paper labs |
| `discover_cache` | TTL cache for federated searches (24h), citation graphs (7d), and Unpaywall (7d) |
| `app_settings` | Theme, language, budget mode, routing, masked provider & academic search keys |
| `llm_usage`, `provider_rate_limits` | Token/cost ledger and latest captured provider rate-limit snapshots |

---

## Hybrid RAG Pipeline

1. **Structure-aware chunking (`chunker.py`):** Preserves LaTeX equations and Markdown tables atomically alongside page numbers and section headings.
2. **Dual indexing (`engine.py`):**
   - Lexical: SQLite **FTS5** (`unicode61` tokenizer, BM25 ranking).
   - Semantic: **`sqlite-vec`** (`vec0`, 384 dims; uses Ollama `nomic-embed-text` when configured, with deterministic local hash fallback).
3. **Fusion & expansion:** Combines lexical and vector ranks via **Reciprocal Rank Fusion (RRF)** and expands neighboring chunk context (parent-child window) for grounded answers with `[Page X · Sec. Y]` citations.

---

## Main API Endpoint Groups

All routes are served by FastAPI under `/api` (default `http://127.0.0.1:8765`):

- **Health & Settings:** `/api/health`, `/api/settings`, `/api/providers/models`, `/api/providers/detect`, `/api/usage`, `/api/mcp/info`
- **Projects & Papers:** `/api/projects`, `/api/projects/{id}/bib`, `/api/projects/{id}/sota-matrix`, `/api/papers`, `/api/projects/{id}/papers/import-identifier`, `/api/papers/{id}/attach-pdf`
- **Reading & Visuals:** `/api/papers/{id}/sections`, `/api/papers/{id}/blocks`, `/api/papers/{id}/figures`, `/api/papers/{id}/visual-plan`, `/api/papers/{id}/pre-reading`, `/api/papers/{id}/prerequisites/{prereq_id}/deep-dive`, `/api/papers/{id}/prepare-sections`
- **Studio 2.0:** `/api/papers/{id}/visualizations/*`, `/api/papers/{id}/studio/artifacts`, `/api/studio/artifacts/{id}/refine`, `/api/studio/artifacts/{id}/pin`, `/api/projects/{id}/studio/artifacts`
- **Discover:** `/api/discover/search`, `/api/discover/graph`, `/api/discover/synthesize`, `/api/projects/{id}/papers/import-discover`
- **Search & Chat:** `/api/search`, `/api/papers/{id}/chat` (SSE streaming), `/api/papers/{id}/chat/partial`

---

## Connecting the Local MCP Server

Folia ships a local **Model Context Protocol (MCP)** server (`backend/mcp/server.py`) so external coding/research agents (such as **Google Antigravity**, **Claude Desktop**, or **Cursor**) can query your local paper library directly.

### Exposed MCP Tools
- `list_projects` — List workspace projects and paper counts.
- `list_papers` — List papers within a project (with status, metadata, and summaries).
- `search_papers` — Run Hybrid RAG (`sqlite-vec` + `FTS5` RRF) across your library.
- `get_paper_section` — Read the full text of a specific section from a paper.
- `pin_block_to_living_paper` — Pin an external insight or note directly into a paper's Living Paper.

### Client Configuration
Open **Settings → MCP server** inside Folia to copy the exact pre-filled JSON snippet for your local path, or adapt this template:

```json
{
  "mcpServers": {
    "folia": {
      "command": "uv",
      "args": [
        "run",
        "--project",
        "/path/to/folia/backend",
        "python",
        "-m",
        "backend.mcp.server"
      ],
      "env": {
        "FOLIA_DATA_DIR": "/path/to/folia/.folia"
      }
    }
  }
}
```
