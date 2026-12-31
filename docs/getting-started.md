# Getting Started

This guide walks through installing Folia locally, importing your first papers, navigating the workspace, and troubleshooting common issues.

---

## Prerequisites

- **Node.js ≥ 20** (includes `npm`)
- **Python 3.12** and **[uv](https://docs.astral.sh/uv/)**
- *(Optional)* **[Ollama](https://ollama.com/)** or **LM Studio** for local, zero-cost AI tasks
- *(Optional)* **Rust / Cargo** + platform webview dependencies if you want to run the native [Tauri v2](https://tauri.app/) shell

---

## Installation

Clone the repository and install frontend and backend dependencies:

```powershell
git clone https://github.com/aitorDiezMateo/folia.git
cd folia
npm install
uv sync --project backend --python 3.12 --extra dev
```

*(On macOS/Linux the same commands work in `bash`/`zsh`.)*

---

## Running in Development

Start both processes in separate terminals:

1. **Backend sidecar** (`http://127.0.0.1:8765`):
   ```powershell
   npm run backend
   ```
   Confirm health at `http://127.0.0.1:8765/api/health`.

2. **Frontend UI** (`http://localhost:1420`):
   ```powershell
   npm run dev
   ```

3. *(Optional)* **Native desktop window**:
   ```powershell
   npx tauri dev
   ```

4. **Search model:** open **Settings → General** and download it (207 MB, once). Folia then searches by meaning, in English and Spanish. Without it, it searches by words. The Windows installer already includes it.

> **Note:** You can open **Settings → General** at any time to switch between **Light / Dark / System** themes and **English / Español** UI and AI output languages.

---

## Importing Your First Papers

Folia supports four import paths:

1. **Drag & Drop anywhere** — Drop one or more `.pdf` files anywhere inside the window. The bottom-right queue tracks parsing, figure extraction, metadata enrichment, and search indexing.
2. **Add PDF button** — Click **`+ Add PDF`** in the top-right corner of the Library (or use the dropdown arrow for identifier import).
3. **Paste a DOI or arXiv ID** — Paste a DOI (e.g. `10.1016/...`), DOI URL, or arXiv ID/URL (e.g. `1706.03762`) straight into the Library omnibar and press `Enter`.
4. **Discover tab** — Search OpenAlex, Semantic Scholar, and arXiv, then click **Import** on any candidate. Open Access PDFs download automatically; paywalled papers save verified metadata with an **Attach PDF** button.

### Paper Statuses & Topic Groups
- Click the circle next to any paper title to cycle its reading status: **Unread**, **Reading**, **Read**, or **Cited**.
- Create custom **Topics** in the left rail or click the sparkle icon (**Suggest topics**) to auto-cluster papers semantically over their local embeddings.
- Click **Export .bib** in the bottom of the left rail to download the project's BibTeX file (also kept automatically synced on disk).

---

## Keyboard Shortcuts

| Shortcut | Action |
|---|---|
| `Ctrl+K` / `Cmd+K` | Open **Command Palette** (jump to papers, projects, Discover, views, theme, language, settings) |
| `Ctrl+L` / `Cmd+L` | Toggle **Copilot** panel inside an open paper tab |
| `Ctrl+B` / `Cmd+B` | Toggle left **Explorer** (Outline, Highlights, Skim, Symbols) inside an open paper tab |
| `Middle-click` | Close an open paper tab |
| `Escape` | Close the topmost popover, dialog, or search box |

---

## Local Data Directory

By default, Folia stores everything inside `.folia/` at the repository root (gitignored):

- `.folia/folia.db` — SQLite database containing projects, papers, parsed sections, chunks, embeddings, Living Paper blocks, Studio artifacts, chat history, Discover cache, usage ledger, and masked settings.
- `.folia/papers/` — Stored PDFs and extracted PNG figures per paper.
- `.folia/bib/` — Auto-synced `.bib` bibliography files per project.

Set the `FOLIA_DATA_DIR` environment variable to move workspace data to another directory.

---

## Troubleshooting

- **Top bar shows "Backend offline":** Ensure `npm run backend` is running on `127.0.0.1:8765` and check terminal output for Python import errors.
- **No AI provider connected:** Open **Settings → AI providers**, add an API key (Anthropic, OpenAI, or Gemini) or enable local Ollama/LM Studio, then click **Save**.
- **Slow first search or PDF parse:** Importing a PDF parses its layout and extracts its figures. Then Folia prepares its search by meaning in the background, at 2 to 4 passages a second. You can already search it by words meanwhile. Subsequent opens of the paper, figures, cached Living Paper sections, and Discover queries load in milliseconds from SQLite.
- **Re-importing an older paper:** Papers saved as `metadata-only` display an **Attach PDF** button in both the Library and Living Paper; attaching the full PDF re-parses, extracts figures, and re-indexes automatically.
