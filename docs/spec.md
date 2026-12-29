# 📄 Folia — Technical & Functional Specifications

> **Status:** Draft v1.0 (Pre-development)
> **Target Platform:** Windows (Desktop, Local-First)
> **Planned License:** Open Source (MIT / Apache 2.0)
> **Supported Languages (UI & AI):** English (`en`) and Spanish (`es`)

## 1. Vision & Value Proposition

**Folia** is a lightweight, **100% local-first** desktop application designed as an **IDE for academic and technical research**. It combines classic reference management (Zotero/Mendeley-style) with advanced Generative AI capabilities aimed at **drastically reducing the time required to read, understand, and organize research papers**.

### Core Design Principles

* **Apple-Inspired Minimalism:** Clean, distraction-free interface with generous whitespace, crisp typography, restrained color usage, and fluid micro-interactions so the paper and its ideas always remain the focal point.

* **Local-First & Privacy:** All PDFs, notes, metadata, and embeddings live on the user's local disk (SQLite + open file formats), easily syncable via Git or personal cloud storage.

* **Multi-Project Workspace:** Users can create and manage an unlimited number of independent research projects within the same workspace, each with its own papers, topic groups, notes, and `.bib` bibliography export.

* **Living Paper (*Documento Vivo*):** AI-generated knowledge (summaries, diagrams, answered questions from chat) is not ephemeral; it can be permanently embedded and edited directly inside the paper's reading view.

* **Bilingual by Design (EN / ES):** Full UI internationalization (i18n) in **English** and **Spanish**, paired with seamless multilingual paper rewriting and Q&A.

* **AI Provider Agnostic:** Native support for cloud APIs (BYOK), local models (Ollama), existing user subscriptions via local CLI adapters, and interoperability through MCP.

### Look & Feel (UI/UX Aesthetic)

* **Visual Style:** Minimalist, Apple-inspired desktop aesthetic (similar to macOS native apps like *Apple Notes*, *Craft*, or *Things 3*), adapted cleanly to Windows.

* **Surfaces & Depth:** Soft neutral backgrounds (full **Light** and **Dark** modes), subtle translucency/blur on sidebars and floating menus, hairline borders (`1px` low-contrast dividers), and soft, diffused shadows.

* **Typography & Hierarchy:** Crisp sans-serif system typography (e.g., Inter / SF Pro fallback) with strong typographic hierarchy and comfortable line-height for long reading sessions; clean monospace for code and BibTeX.

* **Progressive Disclosure:** Zero visual clutter—secondary controls, AI actions, and metadata stay tucked away until needed (via hover states, collapsible sidebars, floating selection menus, and the `Ctrl+K` Command Palette).

* **Motion:** Subtle, responsive transitions for panel resizing, tab switching, and step-by-step diagram animations.

## 2. Technical Architecture (Recommended Stack)

| Layer | Technology | Rationale | 
| ----- | ----- | ----- | 
| **Desktop Shell** | **Tauri v2** (Rust) | Low RAM footprint on Windows and lightweight installers compared to Electron. | 
| **Frontend UI** | **React + TypeScript + Tailwind CSS + i18next** | Mature ecosystem for IDE-like resizable panels and seamless EN/ES localization. | 
| **PDF Viewer** | **PDF.js** + `react-pdf-highlighter-plus` | Accurate rendering, coordinate-based highlighting, and area cropping (equations/figures). | 
| **Visualizations** | **React Flow + ELKjs**, **Mermaid.js**, **Recharts/Plotly** | Deterministic step-by-step architecture diagrams, prerequisite graphs, and table-to-chart conversion. | 
| **Citation Engine** | **Citation.js** (`citeproc-js`) + CSL-JSON | Automated DOI/arXiv resolution and instant export to BibTeX, IEEE, APA, etc. | 
| **Local Backend (Sidecar)** | **Python (FastAPI)** | Direct access to the Python ecosystem for PDF parsing, RAG, embeddings, and LLM orchestration. | 
| **PDF Parsing** | **Docling** / **PyMuPDF4LLM** | Clean conversion to structured Markdown preserving LaTeX formulas and tables. | 
| **Database & RAG** | **SQLite** + `sqlite-vec` + `FTS5` | Metadata, Living Paper blocks, and hybrid search (vector + BM25) in a single local file. | 

## 3. Functional Specifications

### Module 1: Multi-Project Management, References & Topic Grouping (Library Mode)

* **Unlimited Independent Projects:** Create, switch, and organize multiple distinct research projects (e.g., *Multi-Agent Systems*, *Time-Series Forecasting*, *RLHF Literature*), each maintaining isolated collections, notes, and bibliography files.

* **Topic Grouping (Within a Project):**

  * **Manual:** Create custom topic groups inside any project (N:M relationship; a paper can belong to multiple topics).

  * **AI Auto-Grouping:** One-click `✨ Group by Topic` action that runs semantic clustering on paper embeddings and generates clear, descriptive group names.

* **Fast Library Scanning:**

  * **Short Summary (`short_summary`):** A concise 2–3 line description visible directly on each paper card (auto-generated upon import and editable by the user).

  * **Quick Notes (`quick_notes`):** Optional, unobtrusive note field on each card for working reminders (e.g., *"Strong baseline for Section 3"* or *"Check Table 4 metrics"*).

* **Reference Management:**

  * Drag-and-drop PDF import with automatic metadata extraction via **CrossRef**, **arXiv**, and **Semantic Scholar**.

  * Reading statuses (`Unread`, `Reading`, `Read`, `Cited`), tags, and hybrid semantic/lexical search across individual projects or the entire workspace.

  * **Auto-Sync `.bib`:** Automatic synchronization of a local `references.bib` file per project for direct integration with LaTeX/Overleaf.

### Module 2: Reading Mode & "Living Paper"

An IDE-style interface supporting **multiple tabs** (open several papers simultaneously) and **3 resizable panels** (Left Explorer, Center Viewer, Right AI Copilot) + Command Palette (`Ctrl+K`).

#### Center Panel Views

1. **📄 Original PDF:** `PDF.js` viewer with color-coded highlights, area cropping (for formulas/tables), and a contextual floating action menu.

2. **✨ Easy Read (Bilingual / Multilingual):** Rewritten, well-structured Markdown/HTML version of the paper with KaTeX-rendered formulas and original figures.

   * **Target Language Selector:** Native support for **English** and **Spanish** (with an option to preserve standard English technical terms when reading in Spanish).

   * **On-Demand (Lazy) Rewriting + Caching:** Sections are processed on demand when viewed and cached in SQLite to minimize token usage and latency.

3. **◫ Split View:** Original PDF on the left and Easy Read / translated version on the right, synchronized by section.

#### Accelerated Comprehension Phases (Inside the Living Paper)

* **Pre-Reading:**

  * *Plain-Language Brief:* Clear, jargon-free overview answering four core questions: Problem, Proposal, Core Idea, and Key Results.

  * *Prerequisites Panel (Background):* Clearly lists the technical concepts, mathematical foundations, and foundational papers required before reading the document. Each prerequisite includes an expandable explanation with as much depth and length as needed (no artificial time or length limits) so the user can fully grasp it without leaving the app.

  * *Novelty Delta:* Short *Before vs. Now* comparison highlighting what the paper actually changes relative to prior work.

* **Accelerated Reading:**

  * *Telescopic Reading:* Per-section density toggle between *Level 1 (Scan bullet points)*, *Level 2 (Clear explanation)*, and *Level 3 (Jump to original PDF)*.

  * *Table & Figure Translator:* Concise 2-bullet explanation of what each figure or table proves.

  * *Equation Breakdown:* Term-by-term explanation, a small toy numerical example (e.g., $2\times 2$ matrices), and a clean **PyTorch / NumPy** code snippet.

* **In-Situ Augmented Reading (Over the PDF):**

  * *Floating Notation Glossary:* Hovering over symbols or acronyms displays their original definition from earlier in the paper.

  * *Inline Citation Cards:* Hovering/clicking `[14]` displays the cited paper's title, TL;DR (via Semantic Scholar), and whether it already exists in the local workspace.

  * *Skimming Layers:* Optional color-coded automatic highlights (Objective, Methodology, Results, Limitations).

  * *"Reviewer 2" Mode:* Critical audit contrasting Abstract claims against actual experimental tables and surfacing hidden limitations.

### Module 3: Multimodal Q&A & Persistence

* **Explicit Context Scope:** Ask questions scoped to the *Full Paper*, *Current Section*, *Visual Crop* (table/chart/equation), or an entire *Topic Group (Multi-Paper)*.

* **Clickable Citations:** Every answer includes chips like `[Page 4 · Sec. 3.2]` that automatically scroll to and highlight the source paragraph in the PDF viewer.

* **Visual Answers:** The chat can respond with structured text (bullet points), comparison tables, code blocks, or interactive diagrams.

* **Permanent Embedding (`📌 Pin to Paper`):** Any chat response or generated diagram can be embedded as a persistent block (`pinned_qa`) directly into the relevant section of the *Living Paper*. Users can also freely edit or add their own Markdown blocks.

### Module 4: Interactive Visualizations & Diagram Engine

* **1. Step-by-Step Architecture Flows (React Flow + ELKjs):**

  * The LLM outputs a strict **structured JSON** containing `nodes`, `edges`, and `steps` (e.g., stepping through a Transformer architecture with tensor shapes).

  * The frontend computes the layout deterministically (preventing overlaps) and provides *Previous / Play / Next* controls with animated edges and synchronized explanations.

  * Clicking a node jumps directly to the corresponding page in the PDF.

* **2. Algorithm Trace:** Interactive stepper simulating 4–5 iterations of dense pseudocode blocks with toy inputs.

* **3. Prerequisite Graph:** Interactive DAG of foundational concepts and prior papers (highlighting papers already marked as `Read` in the local workspace).

* **4. Table-to-Chart Converter (Recharts/Plotly):** Turns dense numerical result tables into interactive comparison charts.

* **5. Micro-Simulations (Sandbox):** Isolated `iframe` rendering lightweight HTML/SVG/JS components with sliders (e.g., exploring Softmax temperature or attention weights).

### Module 5: Ingestion Pipeline & Hybrid RAG

RAG is specifically used for **Multi-Paper queries**, **precise citation-backed Q&A (especially with local models)**, **semantic library search**, and **automatic topic clustering**. *(Initial summaries, section rewriting, and architecture diagrams receive the full parsed section text directly without RAG).*

1. **Structural Conversion:** `PDF` $\rightarrow$ `Docling / PyMuPDF4LLM` $\rightarrow$ Markdown with heading hierarchy, intact LaTeX, and page mapping.

2. **Structure-Aware Chunking:** Split by sections/paragraphs (\~300–500 tokens with overlap). Tables and equations are preserved as **atomic blocks** (never split).

3. **Contextual Retrieval:** Before embedding, each chunk is prefixed with its structural header: `[Paper: Title (Year) | Sec: X.Y]`.

4. **Storage & Indexing:** Local embeddings (e.g., `nomic-embed-text` / `bge-m3` via Ollama or `sentence-transformers` for strong EN/ES bilingual retrieval) stored in **`sqlite-vec`** alongside an **`FTS5` (BM25)** lexical index.

5. **Hybrid Retrieval:** Combine vector and lexical rankings via **RRF (Reciprocal Rank Fusion)** + window expansion (*Parent-Child*: fetching adjacent chunks within the same section).

### Module 6: AI Providers (3-Layer Architecture)

Flexible profile-based routing (e.g., fast/local model for short summaries, frontier model for equation breakdowns and step-by-step diagrams).

1. **Native Layer (BYOK APIs + Local):**

   * Unified abstraction via **LiteLLM** (or custom adapter) supporting **Anthropic (Claude)**, **OpenAI**, and **Google (Gemini API)**.

   * Native **Ollama** support (auto-detecting models on `localhost:11434`) and OpenAI-compatible local servers (LM Studio).

2. **Subscription Layer via Local CLI (*BYO-CLI - Experimental*):**

   * Headless subprocess adapters allowing users to leverage existing subscriptions if they have **Claude Code** (`claude -p`) or **Gemini CLI** (`gemini -p`) installed and authenticated locally. The app never stores or manages subscription credentials.

3. **Interoperability Layer (Local MCP Server):**

   * Optional local **MCP (Model Context Protocol)** server exposing workspace tools (`search_papers`, `get_paper_section`, `pin_block_to_living_paper`) for direct integration with **Google Antigravity**, **Claude Desktop**, or **Cursor**.

### Module 7: Internationalization (i18n)

* **UI Localization:** Complete interface translation in **English (`en`)** and **Spanish (`es`)** using `i18next`, switchable at runtime from settings.

* **AI Output Language:** Configurable default language (`en` or `es`) for summaries, Living Paper rewrites, prerequisites, and Q&A, with per-paper override support.

## 4. Database Schema (SQLite)

```sql
-- Independent research projects
CREATE TABLE projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT,
    bib_export_path TEXT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Topic groups within a project
CREATE TABLE topic_groups (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    color TEXT,
    is_ai_generated BOOLEAN DEFAULT 0
);

-- Papers and bibliographic metadata
CREATE TABLE papers (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    authors_json TEXT,            -- List of authors
    year INTEGER,
    doi TEXT,
    csl_json TEXT,                -- CSL-JSON standard for Citation.js
    file_path TEXT NOT NULL,      -- Local PDF path
    status TEXT DEFAULT 'unread', -- unread | reading | read | cited
    short_summary TEXT,           -- 2-3 line summary (editable)
    quick_notes TEXT,             -- Optional working notes
    is_indexed BOOLEAN DEFAULT 0,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- N:M relationship between Papers and Topic Groups
CREATE TABLE paper_groups (
    paper_id TEXT REFERENCES papers(id) ON DELETE CASCADE,
    group_id TEXT REFERENCES topic_groups(id) ON DELETE CASCADE,
    PRIMARY KEY (paper_id, group_id)
);

-- Living Paper (Ordered list of JSON blocks per paper)
CREATE TABLE living_blocks (
    id TEXT PRIMARY KEY,
    paper_id TEXT REFERENCES papers(id) ON DELETE CASCADE,
    section_id TEXT,
    order_index INTEGER NOT NULL,
    block_type TEXT NOT NULL,     -- summary | prerequisites | section_bullets | diagram_reactflow | pinned_qa | user_note
    language TEXT DEFAULT 'en',   -- en | es
    content_json TEXT NOT NULL,   -- Structured block payload
    updated_at DATETIME DEFAULT CURRENT_TIMESTAMP
);

-- Chunks for Hybrid RAG (linked to FTS5 and sqlite-vec virtual tables)
CREATE TABLE chunks (
    id TEXT PRIMARY KEY,
    paper_id TEXT REFERENCES papers(id) ON DELETE CASCADE,
    page_number INTEGER,
    section_title TEXT,
    chunk_type TEXT DEFAULT 'text', -- text | table | equation
    content TEXT NOT NULL,
    embedded_text TEXT NOT NULL,
    chunk_index INTEGER NOT NULL
);
```

## 5. Development Roadmap

### Phase 1: MVP (`v0.1` — Core Research Workspace)

* [ ] Setup Tauri v2 + React/TS + `i18next` (EN/ES) + Python Sidecar (FastAPI) + SQLite.

* [ ] Library Mode: Multi-project workspace, PDF import, metadata resolution (CrossRef/arXiv), `short_summary`, `quick_notes`, and BibTeX export (`Citation.js`).

* [ ] Ingestion pipeline with Docling/PyMuPDF4LLM + Hybrid RAG (`sqlite-vec` + `FTS5`).

* [ ] Basic Reading Mode: `PDF.js` viewer with highlighting + Q&A Chat with clickable citations `[Page X]`.

* [ ] AI Provider support: Cloud APIs (OpenAI/Claude/Gemini) + Ollama.

### Phase 2: Differentiation (`v0.2` — The "Wow" Factor)

* [ ] **Living Paper:** Bilingual Easy Read view (EN/ES, lazy + cached), Plain-Language Brief, in-depth Prerequisites Panel, and Telescopic Reading in bullet points.

* [ ] `📌 Pin to Paper` action from chat + inline block editing.

* [ ] **Step-by-Step Diagram Engine** (Structured JSON + React Flow + ELKjs).

* [ ] Equation breakdown (Toy example + PyTorch snippet) and Inline Citation Cards.

* [ ] Manual topic grouping + AI auto-clustering.

### Phase 3: Ecosystem & Rigor (`v0.3`)

* [ ] Multi-Paper RAG with **State-of-the-Art Comparison Matrix** exportable to LaTeX/Markdown tables.

* [ ] **BYO-CLI** adapters (Claude Code / Gemini CLI) and **Local MCP Server** (Google Antigravity / Claude Desktop integration).

* [ ] Skimming Layers (*Scim*), Floating Notation Glossary, and *Reviewer 2* Mode.

* [ ] Table-to-Chart converter and interactive HTML/SVG/JS micro-simulations.

## 6. Suggested Repository Structure

```text
folia/
├── docs/
│   └── spec.md                 # This specification document
├── src/                        # React + TypeScript Frontend (Tauri)
│   ├── locales/                # i18n translation files (en.json, es.json)
│   ├── components/
│   │   ├── library/            # Projects, Topic Groups, Paper Cards
│   │   ├── reader/             # PDF.js Viewer, Living Paper, Split View
│   │   ├── copilot/            # Q&A Chat, React Flow Diagrams, Reading Guide
│   │   └── common/             # Command Palette, Settings, Modals
│   ├── stores/                 # Global state (Zustand)
│   └── services/               # FastAPI HTTP/SSE client + Citation.js
├── src-tauri/                  # Native Windows Shell (Rust + Sidecar config)
├── backend/                    # Python Sidecar (FastAPI)
│   ├── api/                    # REST & SSE Streaming endpoints
│   ├── ingestion/              # Docling/PyMuPDF4LLM + Structure-aware chunker
│   ├── rag/                    # sqlite-vec + FTS5 + RRF + Clustering
│   ├── llm/                    # LiteLLM, Ollama, BYO-CLI adapters
│   ├── mcp/                    # Optional local MCP server
│   └── db/                     # SQLite models and migrations
└── README.md
```

## 7. Git Strategy & Contribution Workflow

Folia follows a lightweight **GitHub Flow** strategy optimized for fast solo iteration and frictionless open-source contributions.

### Branching Model

* **`main` (Protected):** Always stable, buildable, and release-ready. Direct pushes to `main` are disabled once CI is active; all changes enter via Pull Requests.
* **Short-lived Feature/Fix Branches:** Branched directly off `main` using descriptive prefixes:
  * `feat/<short-name>` — New features (e.g., `feat/react-flow-diagrams`, `feat/hybrid-rag`).
  * `fix/<short-name>` — Bug fixes (e.g., `fix/pdf-highlight-offset`).
  * `refactor/<short-name>` — Code restructuring without behavior changes.
  * `docs/<short-name>` — Documentation updates (e.g., `docs/architecture-spec`).
  * `chore/<short-name>` — Tooling, dependencies, CI/CD, and build scripts.

### Commit Convention (Conventional Commits)

All commits and PR titles follow [Conventional Commits](https://www.conventionalcommits.org/) to keep history readable and enable automated changelogs:

```text
<type>(<optional-scope>): <short description in imperative mood>
```

Examples:
* `feat(reader): add split view with synchronized section scrolling`
* `fix(rag): prevent splitting LaTeX equation blocks during chunking`
* `docs(spec): add Git workflow and release strategy`
* `chore(tauri): configure Windows NSIS installer bundle`

### Pull Request & Merge Policy

* **Small, Focused PRs:** Keep each PR scoped to a single feature, module, or bug fix.
* **Squash & Merge:** Use *Squash and Merge* when merging into `main` so the commit history stays linear and clean (one semantic commit per PR). Delete the feature branch immediately after merging.
* **Automated CI Checks (GitHub Actions):**
  * Frontend: TypeScript type-check (`tsc`), lint (`eslint`), and Vite build.
  * Backend: Python lint/format (`ruff`) and unit tests (`pytest`).
  * Desktop: Tauri Rust check (`cargo check`).

### Versioning & Releases

* **Semantic Versioning (`SemVer`):** Releases use Git tags following `vMAJOR.MINOR.PATCH` (starting at `v0.1.0` for the MVP).
* **Automated Windows Builds:** Pushing a version tag (e.g., `git tag v0.1.0 && git push origin v0.1.0`) triggers a GitHub Actions release workflow that compiles the Tauri Windows installer (`.msi` / `.exe`), generates release notes from Conventional Commits, and publishes a GitHub Release.