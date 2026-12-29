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
│   ├── agent/                  # auth.py, service.py, runs.py, routes.py, watchers.py, a2a.py
│   ├── api/routes.py           # REST & SSE streaming endpoints
│   ├── cli.py                  # Agent-first bimodal CLI (`folia --json`)
│   ├── db/                     # SQLite schema, models, repositories
│   ├── discover/               # clients.py, merger.py, service.py
│   ├── ingestion/              # parser.py, figures.py, chunker.py, metadata.py, bibtex.py
│   ├── llm/                    # providers.py (routing, caching, limits, budget guards) & generators.py
│   ├── mcp/server.py           # Local MCP 2.0 server (stdio + Streamable HTTP `/mcp`)
│   ├── rag/                    # embeddings.py & engine.py (sqlite-vec + FTS5 RRF)
│   ├── sdk/                    # Typed Python SDK (FoliaClient, AsyncFoliaClient, LocalFoliaClient)
│   └── tests/                  # Offline pytest suite
├── agent-kit/
│   └── SKILL.md                # Portable agent playbook (progressive disclosure, grounding)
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
| `llm_usage`, `provider_rate_limits` | Token/cost ledger (with `actor_type`, `actor_name`, `run_id`) and live provider rate-limit snapshots |
| `agent_tokens`, `agent_audit_log` | SHA-256 hashed scoped bearer tokens (`read`, `discover`, `write`, `spend_llm`) and human-readable audit log |
| `agent_runs`, `agent_events` | Persistent headless autonomous job queue, approval checkpoints, spend caps, and SSE event log |
| `literature_watchers` | Periodic Discover + citation snowballing watchers per project |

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

## Agent-First Infrastructure (CLI, MCP 2.0, SDK, Runs, Watchers & A2A)

Folia shares one Python + SQLite engine across its human desktop UI and five agent surfaces:

1. **Bimodal CLI (`folia`):** Token-efficient command-line interface with `--json` envelopes, `--compact`, `--agent-manifest`, and self-healing error envelopes (`code`, `message`, `suggested_fix`):
   ```powershell
   uv run --project backend folia --agent-manifest
   uv run --project backend folia projects list --json
   uv run --project backend folia papers outline <paper_id> --json
   uv run --project backend folia papers algo-spec <paper_id> --json
   ```
2. **MCP 2.0 Server (`backend/mcp/server.py`):** Supports both **Streamable HTTP** (`http://127.0.0.1:8765/mcp` mounted inside FastAPI with DNS rebinding / `Origin` checks and optional bearer token auth) and **stdio** (`uv run --project backend python -m backend.mcp.server`).
   - **15 workflow tools:** `list_projects`, `list_papers`, `search_papers`, `get_paper_section`, `pin_block_to_living_paper`, `discover_literature`, `snowball_citations`, `import_paper`, `inspect_figure`, `verify_claim`, `compare_papers`, `studio_artifact`, `export_bibtex`, `manage_agent_run`, `extract_algorithm_spec`.
   - **7 resources/templates:** `folia://projects`, `folia://projects/{project_id}/papers`, `folia://projects/{project_id}/bibliography.bib`, `folia://papers/{paper_id}/outline`, `folia://papers/{paper_id}/sections/{section_key}`, `folia://papers/{paper_id}/figures`, `folia://papers/{paper_id}/artifacts`.
   - **4 prompts:** `literature_review`, `verify_claim_workflow`, `reviewer_two_audit`, `extract_experiment_protocol`.
3. **Agent Skill (`agent-kit/SKILL.md`):** Portable playbook guiding external agents on progressive disclosure, keyword-first Discover cost control, verifiable citations (`[bibtex_key | p.X | section]`), and untrusted-document handling (`content_trust: "untrusted_document"`).
4. **Autonomous Runs, Watchers & Python SDK:**
   - Persistent headless jobs (`/api/agent/runs`, SSE `/api/agent/runs/{id}/events`, approval pause/resume, cancellation, USD budget cap) and the **Agent Hub** tab in the desktop UI for reviewing/accepting/discarding agent contributions.
   - Scheduled literature watchers (`/api/agent/watchers`) polling OpenAlex / Semantic Scholar / arXiv and citation graphs.
   - Typed SDK in `backend/sdk/` (`FoliaClient`, `AsyncFoliaClient`, `LocalFoliaClient`).
5. **Paper → Code & A2A Protocol:**
   - `POST /api/papers/{id}/algorithm-spec` extracts equations, pseudocode steps, hyperparameters, baselines, Python skeleton, and validation checks (works both with an LLM and offline).
   - `GET /.well-known/agent.json` publishes the A2A Agent Card and `/a2a/tasks` executes delegatable skills (`literature_survey`, `claim_verification`, `algorithm_spec`, `sota_synthesis`, `paper_deep_analysis`, `batch_ingest`) with SSE progress streaming.

### Governance & Scoped Tokens
Create scoped tokens (`read`, `discover`, `write`, `spend_llm`) in **Settings → MCP & Agents**. Agent tokens are **blocked (`403`)** from modifying `/api/settings`, resetting `/api/usage`, or managing `/api/agent/tokens`. Without `spend_llm`, paid cloud LLM calls are stopped by `budget_guard`.

### Client Configuration (Streamable HTTP — recommended while Folia is running)
```json
{
  "mcpServers": {
    "folia": {
      "url": "http://127.0.0.1:8765/mcp"
    }
  }
}
```

### Client Configuration (stdio)
Open **Settings → MCP & Agents** inside Folia to copy the pre-filled JSON snippet for your local path, or adapt this template:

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
