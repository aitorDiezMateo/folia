# MCP Server & Technical Architecture

This guide covers Folia's technical stack, storage layout, search, REST API groups, and how to connect external AI clients through Folia's **local MCP server**.

---

## System Architecture

```text
folia/
├── src/                        # React 19 + TypeScript + Tailwind v4 + Zustand + i18next
│   ├── components/
│   │   ├── common/             # Modals, Settings, CommandPalette, MarkdownRenderer, UsagePanel
│   │   ├── copilot/            # CopilotPanel, Studio 2.0, FlowCanvas, ResultChart, Artifact*
│   │   ├── discover/           # DiscoverView, DiscoverResultRow
│   │   ├── library/            # LibraryView, ReviewView, TablesView, MultiPaperStudioModal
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
│   ├── evals/retrieval.py      # Search quality on public test sets
│   ├── mcp/                    # server.py (tools, resources, prompts), clients.py (Connect), local_access.py
│   ├── rag/                    # engine.py, fulltext.py, embeddings.py, local_models.py, indexer.py
│   ├── research/               # evidence, references, alerts, review log, tables, reading context
│   ├── sdk/                    # Typed Python SDK (FoliaClient, AsyncFoliaClient, LocalFoliaClient)
│   └── tests/                  # Offline pytest suite
├── agent-kit/
│   └── SKILL.md                # Portable agent playbook (progressive disclosure, grounding)
└── src-tauri/                  # Tauri v2 desktop shell
    └── src/bin/folia-mcp.rs    # Bridge that agent apps start; it opens Folia when needed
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
| `chunks`, `chunks_fts`, `chunk_vectors`, `index_state` | Passages with their pages, the full-text index (FTS5, BM25) and one vector per passage, tagged with the model that made it |
| `reading_context` | What is open in the reader, so an agent can be asked about "this section" |
| `paper_alerts` | Retractions, corrections and newer versions of the papers in the library |
| `review_searches`, `review_decisions` | Review log: each saved search with its results, and what was included or excluded and why |
| `extraction_tables`, `extraction_cells` | Comparison tables, where each cell keeps its quote and page |
| `chat_messages` | Paper and topic-group Copilot history |
| `studio_artifacts` | Versioned Studio 2.0 artifacts and multi-paper labs |
| `discover_cache` | TTL cache for federated searches (24h), citation graphs (7d), and Unpaywall (7d) |
| `app_settings` | Theme, language, budget mode, routing, masked provider & academic search keys |
| `llm_usage`, `provider_rate_limits` | Token/cost ledger (with `actor_type`, `actor_name`, `run_id`) and live provider rate-limit snapshots |
| `agent_tokens`, `agent_audit_log` | SHA-256 hashed scoped bearer tokens (`read`, `discover`, `write`, `spend_llm`) and human-readable audit log |
| `agent_runs`, `agent_events` | Persistent headless autonomous job queue, approval checkpoints, spend caps, and SSE event log |
| `literature_watchers` | Periodic Discover + citation snowballing watchers per project |

---

## Search

1. **Passages (`chunker.py`):** Text is cut along the structure of the paper. Equations and tables stay whole, and each passage records the pages it was found on by matching its text against the PDF.
2. **Two indexes (`rag/`):**
   - Words: SQLite **FTS5** with stemming, ranked with BM25 over title, section and text.
   - Meaning: vectors from **EmbeddingGemma 2**, which ships with the installer and runs on the processor. Settings also offers the lighter Bekko a8m, and Ollama. If no model is available, search uses words alone and says so. It never makes up vectors.
3. **Combination (`engine.py`):** The BM25 score is divided by the highest the question could reach, and the similarity is standardised over the passages searched. A question in Spanish over English papers matches few words, so the ranking follows the vectors without detecting the language.
4. **Context:** Each result includes its neighbouring passages, its page range and how close it is (`high`, `medium` or `low`). Close does not mean that it supports a claim.

[Search benchmarks](search-benchmarks.md) has the results on public test sets and how to repeat them.

---

## Main API Endpoint Groups

All routes are served by FastAPI under `/api` (default `http://127.0.0.1:8765`):

- **Health & Settings:** `/api/health`, `/api/settings`, `/api/providers/models`, `/api/providers/detect`, `/api/usage`, `/api/mcp/info`
- **Projects & Papers:** `/api/projects`, `/api/projects/{id}/bib`, `/api/projects/{id}/sota-matrix`, `/api/papers`, `/api/projects/{id}/papers/import-identifier`, `/api/papers/{id}/attach-pdf`
- **Reading & Visuals:** `/api/papers/{id}/sections`, `/api/papers/{id}/blocks`, `/api/papers/{id}/figures`, `/api/papers/{id}/visual-plan`, `/api/papers/{id}/pre-reading`, `/api/papers/{id}/prerequisites/{prereq_id}/deep-dive`, `/api/papers/{id}/prepare-sections`
- **Studio 2.0:** `/api/papers/{id}/visualizations/*`, `/api/papers/{id}/studio/artifacts`, `/api/studio/artifacts/{id}/refine`, `/api/studio/artifacts/{id}/pin`, `/api/projects/{id}/studio/artifacts`
- **Discover:** `/api/discover/search`, `/api/discover/graph`, `/api/discover/synthesize`, `/api/projects/{id}/papers/import-discover`
- **Research:** `/api/evidence`, `/api/quotes/check`, `/api/references/check`, `/api/alerts`, `/api/reading-context`, `/api/projects/{id}/review`, `/api/projects/{id}/tables`, `/api/tables/{id}`
- **Agent apps:** `/api/mcp/clients`, `/api/mcp/bundle`
- **Search & Chat:** `/api/search`, `/api/search/index`, `/api/papers/{id}/chat` (SSE streaming), `/api/papers/{id}/chat/partial`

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
2. **MCP server (`backend/mcp/server.py`):** Reached through the **`folia-mcp` bridge** (recommended: it opens Folia when needed), over **Streamable HTTP** at `http://127.0.0.1:8765/mcp`, or over **stdio** from the source code.
   - **20 tools:**

     | For | Tools |
     |---|---|
     | Reading the library | `list_projects`, `list_papers`, `search_papers`, `get_paper_section`, `get_reading_context`, `inspect_figure` |
     | Checking | `find_evidence`, `check_quotes`, `check_references`, `list_paper_alerts` |
     | Finding papers | `discover_literature`, `snowball_citations`, `import_paper` |
     | Reviews | `review_log`, `extraction_table` |
     | Writing and output | `pin_block_to_living_paper`, `studio_artifact`, `extract_algorithm_spec`, `export_bibtex`, `manage_agent_run` |

   - **6 resources:** `folia://projects`, `folia://projects/{project_id}/papers`, `folia://projects/{project_id}/bibliography.bib`, `folia://projects/{project_id}/review.md`, `folia://papers/{paper_id}/outline`, `folia://papers/{paper_id}/sections/{section_key}`.
   - **5 prompts:** `literature_review`, `verify_claim`, `check_manuscript`, `reviewer_two_audit`, `extract_experiment_protocol`.
   - `find_evidence` returns passages for the agent to judge. It gives no verdict, because closeness in meaning does not tell support from contradiction.
3. **Agent Skill (`agent-kit/SKILL.md`):** Portable playbook guiding external agents on progressive disclosure, keyword-first Discover cost control, verifiable citations (`[bibtex_key | p.X | section]`), and untrusted-document handling (`content_trust: "untrusted_document"`).
4. **Autonomous Runs, Watchers & Python SDK:**
   - Persistent headless jobs (`/api/agent/runs`, SSE `/api/agent/runs/{id}/events`, approval pause/resume, cancellation, USD budget cap) and the **Agent Hub** tab in the desktop UI for reviewing/accepting/discarding agent contributions.
   - Scheduled literature watchers (`/api/agent/watchers`) polling OpenAlex / Semantic Scholar / arXiv and citation graphs.
   - Typed SDK in `backend/sdk/` (`FoliaClient`, `AsyncFoliaClient`, `LocalFoliaClient`).
5. **Paper → Code & A2A Protocol:**
   - `POST /api/papers/{id}/algorithm-spec` extracts equations, pseudocode steps, hyperparameters, baselines, Python skeleton, and validation checks (works both with an LLM and offline).
   - `GET /.well-known/agent.json` publishes the A2A Agent Card and `/a2a/tasks` executes delegatable skills (`literature_survey`, `claim_verification`, `algorithm_spec`, `sota_synthesis`, `paper_deep_analysis`, `batch_ingest`) with SSE progress streaming.

### Permissions

- Every connection to `/mcp` needs a token. The bridge uses one that Folia creates for this computer. Other programs need their own, from **Settings → Agent apps**.
- A token can `read`, `discover` (search outside), `write` to the library and `spend_llm`. Agents on this computer start with the first three. Without `spend_llm`, `budget_guard` stops paid calls. Importing a paper still works: its short summary is then taken from the abstract instead of written by the AI provider.
- An agent gets a `403` if it tries to change settings, reset usage, create tokens, connect programs, review agents' work or approve a run. Those are for the person using Folia.
- `/mcp` rejects requests whose `Host` or `Origin` is not this computer.

### Connecting an app

Open **Settings → Agent apps** and choose **Connect** next to your app, then restart it. Folia adds itself to that app's configuration and leaves the rest alone. For Claude Desktop, the same screen can also save a `.mcpb` file to install.

For any other app, copy the configuration from that screen. It looks like this:

```json
{
  "mcpServers": {
    "folia": {
      "command": "C:\\path\\to\\Folia\\folia-mcp.exe",
      "args": ["--data-dir", "C:\\path\\to\\Folia data"]
    }
  }
}
```

Apps that only accept an address need a token, and Folia must be open:

```json
{
  "mcpServers": {
    "folia": {
      "url": "http://127.0.0.1:8765/mcp",
      "headers": { "Authorization": "Bearer folia_tok_..." }
    }
  }
}
```

### From the source code (stdio)

```json
{
  "mcpServers": {
    "folia": {
      "command": "uv",
      "args": ["run", "--project", "/path/to/folia/backend", "python", "-m", "backend.mcp.server"],
      "env": { "FOLIA_DATA_DIR": "/path/to/folia/.folia" }
    }
  }
}
```
