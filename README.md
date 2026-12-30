# Folia

**Local-first, AI-native desktop IDE for reading, searching, and experimenting with academic papers.**

[![Tauri v2](https://img.shields.io/badge/Tauri-v2-24C8DB?logo=tauri&logoColor=white)](https://tauri.app/)
[![React 19](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=111)](https://react.dev/)
[![TypeScript](https://img.shields.io/badge/TypeScript-5.8-3178C6?logo=typescript&logoColor=white)](https://www.typescriptlang.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Python%203.12-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![SQLite](https://img.shields.io/badge/SQLite-sqlite--vec%20%2B%20FTS5-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

Folia combines a clean, distraction-free editorial reader with an interactive visual Studio, federated academic search, and Hybrid RAG — all backed by a single local SQLite database. Your PDFs, highlights, generated visuals, notes, and API keys stay on your machine.

![Folia Split Reader — Original PDF, Living Paper, and grounded Copilot](docs/screenshots/split-reader.png)

---

## Why Folia?

- **100% Local-First Workspace** — Every paper, highlight, chat thread, visual artifact, cache entry, and usage record lives in `.folia/folia.db` (or `FOLIA_DATA_DIR`). Auto-syncs a `.bib` file per project.
- **Editorial, Zero-Clutter UI** — Designed with calm typography, hairline dividers, continuous PDF scrolling, dark and light themes, and full **English / Spanish** (`EN / ES`) parity.
- **Visual, AI-Native Reading** — Extracts original PDF figures with *"What to look for"* explanations, embeds interactive diagrams/charts/simulations directly into sections, and supports live `folia-flow`, `folia-chart`, and sandboxed `folia-anim` blocks in both Living Paper and Copilot.
- **Cost & Rate-Limit Transparency** — Profile-based routing (`fast` / `balanced` / `frontier`), live provider model catalogs, Anthropic prompt caching, `Eco / Balanced / Auto` budget modes, local **Ollama** routing for free fast tasks, and a live **Usage & savings** panel.
- **AI-Assisted Paper Discovery** — Federated search across **OpenAlex**, **Semantic Scholar**, **arXiv**, and **Crossref** with conceptual multi-facet planning, honest coverage verdicts (`high` / `partial` / `none`), gap notes, project-aware recommendations, simultaneous local library co-search, 1-click topic watchers, citation snowballing, and legal Open Access PDF downloads (plus **Unpaywall** fallback).
- **Agent-First Infrastructure (Dual Human + Agent)** — Exposes a bimodal CLI (`folia --json`), **MCP 2.0** (Streamable HTTP `/mcp` + `stdio`, 15 tools, 7 resources, 4 prompts), `agent-kit/SKILL.md`, typed Python SDK, scoped bearer tokens with spend caps, an **Agent Hub** tab for headless runs/reviews/watchers, **Paper → Code** algorithm specs, and an **A2A** Agent Card (`/.well-known/agent.json`).

---

## Feature Showcase

### 1. Multi-Project Library & Hybrid RAG
Organize independent research projects with N:M color-coded topic groups (manual or one-click AI clustering), reading statuses, inline summaries, and quick notes. Search across the active project or entire workspace using local **vector (`sqlite-vec`) + BM25 (`FTS5`) Hybrid RAG with Reciprocal Rank Fusion (RRF)**. Paste a DOI or arXiv ID straight into the omnibar to import instantly.

![Folia Multi-Project Library](docs/screenshots/library.png)

---

### 2. Visual Living Paper & Original PDF Reader
Switch effortlessly between **PDF**, **Living Paper**, **Split**, and **Studio** modes:
- **PDF Viewer:** Continuous scroll, color-coded persistent highlights, region cropping (`Capture`), clickable citations, notation glossary, and skimming layers.
- **Living Paper:** Magazine-style rewriting (`Key points` / `Full read` / `My notes`) with **In brief**, lazy **Prerequisites** deep dives, and pinned answers/notes woven directly beside each section.
- **Extracted Figures:** PyMuPDF locates raster and vector figures from the original PDF and renders them on a clean white paper mat with AI guidance on what to inspect.
- **Native Inline Visuals:** Both Living Paper and Copilot can render live `folia-flow` diagrams, `folia-chart` charts, and sandboxed `folia-anim` interactive explainers.

![Folia Living Paper with extracted Figure 1 and AI explanation](docs/screenshots/living-paper.png)

---

### 3. Studio 2.0 — Interactive Artifact Lab
Turn any paper, section, figure, PDF capture, or group of papers into persistent interactive learning tools:
- **6 Built-in Presets:** Architecture Flow (`@xyflow/react` + `ELKjs`), Algorithm Trace (clickable pseudocode lines & variable history), Prerequisite Graph (linked to your reading status), Table → Chart (`Recharts`), Micro-Simulation (sandboxed HTML/JS with sliders), and Reviewer 2 Audit.
- **Custom Interactive Labs (`+ New`):** Generate full interactive explorers combining diagrams, controls, and animations with versioned iterative refinement (*"Add a slider for λ"*, *"Simplify to 4 blocks"*).
- **Pin, Export & Multi-Paper:** Pin snapshots into Living Paper, export to HTML / SVG / Markdown / JSON, or launch **Studio across papers** and the **SOTA Comparison Matrix** (Markdown & LaTeX) from the Library rail.

![Folia Studio 2.0 Architecture Flow with step player and refine bar](docs/screenshots/studio.png)

---

### 4. Discover — AI-Assisted Academic Search & Snowballing
Find real, verified papers without hallucinated references:
- **Conceptual AI Search & Honest Coverage:** Describe a research question or niche multi-concept idea in English or Spanish. Folia decomposes it into complementary queries, tags **Direct match** vs. **Related angle**, writes a grounded summary with an honest coverage verdict (**Strong** / **Partial** / **No direct match**), highlights missing gaps, suggests clickable follow-up queries, and lets you click **Watch this topic**.
- **Project-Aware Recommendations & Local Co-Search:** Opening Discover shows **Recommended for `<Project>`** (24h cached by library fingerprint via Semantic Scholar Recommendations + OpenAlex + arXiv). Every search also runs zero-cost Hybrid RAG locally to surface **Already in your library** matches with 1-click PDF jump.
- **Clear PDF Availability:** Every result flags **`PDF`** (direct legal OA download), **`OA · PDF?`** (Unpaywall lookup on import), or **`DOI`** (paywalled — imports verified metadata ready for **`Attach PDF`**).
- **Citation Snowballing:** Jump into **Cited by** (OpenAlex sorted by citations), **References**, and **Related** with a navigable breadcrumb trail — accessible from Discover, the Library, and Living Paper.

![Folia Discover in Light mode showing AI search plan and results](docs/screenshots/discover.png)

---

### 5. Agent-First Infrastructure & Agent Hub
Folia exposes its core engine to both humans and autonomous agents over **MCP 2.0** (Streamable HTTP `/mcp` and `stdio`, 15 tools, 7 resources, 4 prompts), a bimodal **CLI** (`folia --json`), a typed **Python SDK** (`backend.sdk`), **Paper → Code** algorithm specs, scheduled **literature watchers**, and an **A2A** Agent Card (`/.well-known/agent.json`). The **Agent Hub** tab lets you launch capped headless runs, approve checkpoints, review/accept/discard agent contributions, manage watchers, and inspect the audit trail.

![Folia Agent Hub in Light mode](docs/screenshots/agent-hub.png)

---

## Architecture Overview

```mermaid
flowchart LR
    UI["React 19 + TS + Tailwind\n(Vite / Tauri v2 Desktop)"]
    API["FastAPI Sidecar\n(127.0.0.1:8765)"]
    DB["SQLite + sqlite-vec + FTS5\n(.folia/folia.db)"]
    LLM["3-Layer AI Router\n(Cloud APIs · Ollama/LM Studio · CLI)"]
    ACAD["Academic APIs\n(OpenAlex · S2 · arXiv · Crossref · Unpaywall)"]
    MCP["Agent Surfaces\n(MCP 2.0 · CLI · Python SDK · A2A)"]

    UI <-->|"REST + SSE Streaming"| API
    API <--> DB
    API <--> LLM
    API <--> ACAD
    MCP <--> API
    MCP <--> DB
```

| Layer | Technologies |
|---|---|
| **Desktop & UI** | Tauri v2, React 19, TypeScript, Tailwind CSS v4, Zustand, i18next (`EN` / `ES`) |
| **Document & Visuals** | PDF.js, PyMuPDF (`pymupdf`), `@xyflow/react`, `elkjs`, Recharts, KaTeX, `react-markdown` |
| **Backend Sidecar** | Python 3.12, FastAPI, Pydantic, `httpx`, `uv` |
| **Local Storage & RAG** | SQLite (WAL), `sqlite-vec` (vector search), FTS5 (BM25), Reciprocal Rank Fusion |
| **AI Providers** | Anthropic, OpenAI, Google Gemini, Ollama, LM Studio, experimental `claude -p` / `gemini -p` |
| **Academic Search** | OpenAlex, Semantic Scholar Graph & Recommendations, arXiv Atom API, Crossref, Unpaywall |

---

## Quick Start

### Desktop Installers (Windows)
Download the latest standalone `.exe` (NSIS) or `.msi` installer from GitHub Releases — the Python sidecar is bundled inside (`%LOCALAPPDATA%\Folia` stores your local database, PDFs, and settings). On macOS and Linux, run from source below. See [`CHANGELOG.md`](CHANGELOG.md) for release notes.

### Prerequisites
- **Node.js** ≥ 20 and `npm`
- **Python 3.12** and **[uv](https://docs.astral.sh/uv/)**
- *(Optional)* **[Ollama](https://ollama.com/)** for free local `fast` tasks and embeddings (`qwen2.5:7b` + `nomic-embed-text`)
- *(Optional)* **Rust / Cargo** to launch or package the native Tauri v2 desktop app

### 1. Install dependencies
```powershell
npm install
uv sync --project backend --python 3.12 --extra dev
```

### 2. Start the backend and frontend
Terminal 1 — FastAPI sidecar (`http://127.0.0.1:8765`):
```powershell
npm run backend
```

Terminal 2 — Vite frontend (`http://localhost:1420`):
```powershell
npm run dev
```

*(With Rust installed, launch the native desktop shell via `npx tauri dev`.)*

### 3. Configure AI & Academic Search (Optional)
Open **Settings** (gear icon, top right):
- **AI providers & Models:** Add your API key (stored locally in `.folia/folia.db`, never in git) or click **Detect** to route `fast` tasks to local **Ollama** / **LM Studio**.
- **Academic Search:** Optionally add free **OpenAlex** / **Semantic Scholar** API keys and a **Crossref / Unpaywall** contact email for higher quotas and Green OA PDF discovery. Folia also works without keys under public limits.

### 4. Run checks & tests
```powershell
# Frontend
npm run typecheck
npm run lint
npm run build

# Backend
uv run --project backend ruff check backend
uv run --project backend pytest backend/tests -v
```

### 5. Connect agents (MCP 2.0, CLI, SDK & A2A)
```powershell
# Bimodal agent CLI
uv run --project backend folia --agent-manifest

# MCP 2.0 Streamable HTTP (served automatically by the backend)
#   http://127.0.0.1:8765/mcp

# MCP 2.0 stdio server
uv run --project backend python -m backend.mcp.server

# A2A Agent Card
#   http://127.0.0.1:8765/.well-known/agent.json
```
See [`agent-kit/SKILL.md`](agent-kit/SKILL.md) and [`docs/mcp-and-architecture.md`](docs/mcp-and-architecture.md) for tokens, scopes, autonomous runs, literature watchers, and Paper → Code specs.

---

## Documentation & Guides

| Guide | What it covers |
|---|---|
| [Getting Started](docs/getting-started.md) | Full setup, importing papers, shortcuts, workspace data, and troubleshooting |
| [AI Providers & Cost Control](docs/ai-providers-and-cost-control.md) | Cloud & Ollama setup, profile routing, prompt caching, budget modes, and live rate limits |
| [Discover & Academic APIs](docs/discover-and-academic-apis.md) | AI vs. Keyword search, citation snowballing, OA PDF cascade, caching, and API keys |
| [Studio 2.0 & Living Paper](docs/studio-and-living-paper.md) | Extracted figures, inline visual blocks, interactive labs, refinement, pinning, and exports |
| [MCP Server & Architecture](docs/mcp-and-architecture.md) | Technical architecture, SQLite schema, Hybrid RAG, REST routes, and MCP client config |
| [Full Technical Spec](docs/spec.md) | Original functional and technical specification |

---

## Privacy & Security
- All API keys (AI providers and academic search) are saved exclusively in your local gitignored `.folia/folia.db`, masked in responses (`••••XXXX`), and never committed to source control.
- Generated HTML simulations and `folia-anim` blocks execute inside sandboxed iframes (`sandbox="allow-scripts"`, no `allow-same-origin`) with a strict Content Security Policy blocking network access.
- Folia only downloads PDFs from legal Open Access sources; paywalled papers save verified metadata with a direct publisher link and **Attach PDF**.

## License
Released under the [MIT License](LICENSE).
