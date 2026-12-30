# Changelog

All notable changes to Folia are documented in this file.
This project adheres to [Semantic Versioning](https://semver.org/).

## [1.0.0] - 2026-12-29

### Added
- **Standalone Windows Desktop Packaging (Tauri v2 + PyInstaller Sidecar):**
  - Bundled FastAPI/SQLite/PyMuPDF/`sqlite-vec` backend via `scripts/build-sidecar.py` and `externalBin`.
  - Automatic OS-standard data directory when running packaged (`%LOCALAPPDATA%\Folia` on Windows, `~/Library/Application Support/Folia` on macOS, `~/.local/share/folia` on Linux), overridable via `FOLIA_DATA_DIR`.
  - Silent Windows sidecar launch (`CREATE_NO_WINDOW`), port pre-check, and clean process-tree teardown on exit.
  - Release workflow builds and smoke-tests the standalone Windows sidecar before packaging `.exe` (NSIS) and `.msi` installers.
- **Local-First Multi-Project Research IDE:**
  - SQLite (WAL) workspace with N:M color-coded topic groups, AI auto-clustering, reading statuses, auto-synced `.bib` exports, and Hybrid RAG (`sqlite-vec` + `FTS5` RRF).
  - Continuous PDF viewer with persistent highlights, area cropping, clickable citations, skimming layers, and notation glossary.
- **Visual Living Paper & Studio 2.0:**
  - Editorial magazine-style Living Paper (`EN / ES`) with extracted PDF figures, lazy prerequisite deep dives, and inline `folia-flow`, `folia-chart`, and sandboxed `folia-anim` blocks.
  - Interactive Studio 2.0 artifact lab with 6 built-in presets, custom versioned HTML labs, refinement bar, pinning, exports, and multi-paper comparisons (`SOTA Matrix` + `Studio across papers`).
- **AI-Assisted Discover:**
  - Federated search across OpenAlex, Semantic Scholar, arXiv, Crossref, and Unpaywall OA PDF fallback with SQLite caching and polite rate limiting.
  - Conceptual multi-facet AI planning, honest coverage verdict (`high` / `partial` / `none`), grounded summary, gap note, clickable follow-up queries, and 1-click topic watcher creation.
  - Project-aware personalized recommendations (`GET /api/discover/recommendations`) cached 24h by library fingerprint.
  - Simultaneous local library co-search (`Already in your library`) with noise filtering, deduplication, and 1-click PDF jump.
- **AI Provider Routing, Cost Transparency & Local Ollama:**
  - Profile-based routing (`fast` / `balanced` / `frontier`) across Anthropic, OpenAI, Gemini, Ollama, LM Studio, and experimental CLI adapters.
  - Live provider model catalogs, prompt caching, `Eco / Balanced / Auto` budget modes, usage ledger, live rate-limit headers, and automatic Anthropic 404 model fallback.
- **Agent-First Infrastructure:**
  - MCP 2.0 (`stdio` + Streamable HTTP `/mcp`), bimodal CLI (`folia --json`), typed Python SDK, scoped bearer tokens with daily budget caps, audit trail, Agent Hub, headless runs with approval checkpoints, literature watchers, Paper → Code `algorithm_spec`, and A2A Agent Card (`/.well-known/agent.json`).

### Interface
- Reviewed every view in light and dark, English and Spanish, with one set of tokens and shared components. [`DESIGN.md`](DESIGN.md) documents it.
- Bundled Geist, Geist Mono and Newsreader. The desktop app's content policy blocked the remote fonts, so it was falling back to system ones.
- Loading states take the shape of the content, empty states explain how to start, and failures offer a retry in place.
- Keyboard and screen reader support: skip link, landmarks, labelled fields, focus handling in dialogs and menus, and focusable scroll areas.
- The desktop app waits for its bundled service on launch instead of reporting it as down.
- Dialogs load separately, which halves the initial script (967 kB to 472 kB).
- `npm run typecheck` now checks the frontend. It used to run without checking any file.

### Security & Reliability
- Enabled strict Tauri WebView CSP allowing only local assets and loopback `127.0.0.1:8765`.
- Added SSRF protection and validated manual redirect hops (blocking loopback, private, link-local, and metadata IPs) to `download_pdf`.
- Restricted CORS to explicit localhost / Tauri origins and masked API keys (`••••XXXX`).
- Added disk cleanup (PDFs, extracted figures, managed `.bib`) on project deletion, shared `PYMUPDF_LOCK` thread safety, and non-blocking `asyncio.to_thread` PDF parsing.
