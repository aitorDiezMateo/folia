# Studio 2.0 & Living Paper

Folia is built to help you go beyond passive PDF reading: understand a paper's structure at a glance, inspect original figures with context, and experiment directly with algorithms and metrics.

---

## Visual Living Paper

Open any paper and select **Living Paper** (or **Split** to keep the original PDF visible beside it).

### Reading Views & Language Toggle
- **Key points** — Fast scan of the core claims and structure.
- **Full read** — Magazine-style rewriting of the paper sections with lazy progressive generation based on your **Token budget mode** (`Eco` / `Balanced` / `Auto`).
- **My notes** — Focus strictly on your annotations, pinned Copilot answers, and pinned Studio artifacts.
- **`EN / ES` toggle** — Translates the Living Paper view cleanly while optionally preserving standard English research terminology.

### Core Blocks
- **In brief** — Structured summary covering *Problem*, *Proposal*, *Core idea*, and *Key results*.
- **What's new** — Side-by-side *Before vs. Now* novelty delta.
- **Useful to know first** — Concise prerequisite cards; click any card to generate and cache its full deep-dive explanation on demand.
- **Extracted PDF figures** — Original raster and vector figures cropped straight from the PDF via PyMuPDF, shown on a white paper mat with page jump chips, lightbox zoom, and AI *"What to look for"* notes.
- **Inline Visual Cards** — The backend's Visual Director automatically places 2–3 high-value interactive visuals (`Architecture Flow`, `Table → Chart`, `Algorithm Trace`, or `Micro-Simulation`) inside the matching sections, with an **Open in Studio** button.
- **References & library cross-links** — Shows which cited works are already in your local library (clickable to open directly).

### Native Markdown Visual Blocks
Both **Living Paper** and streaming **Copilot** responses can render live structured visual fences:

- ```` ```folia-flow ... ``` ```` — Interactive architecture/pipeline diagram rendered with Folia's visual style.
- ```` ```folia-chart ... ``` ```` — Interactive bar/line chart (`Recharts`) built from data in the active section.
- ```` ```folia-anim ... ``` ```` — Isolated, sandboxed interactive HTML/SVG/JS animation explaining a dynamic concept.

Malformed JSON safely falls back to a collapsible raw block rather than breaking the reading view.

---

## Studio 2.0 — Flexible Artifact Lab

Click **Studio** in the reader toolbar (or **Open in Studio** from any inline visual card).

### 6 Built-in Presets
1. **Architecture Flow** — Interactive ELK-laid-out pipeline (`@xyflow/react`) with step-by-step playback, tensor shapes, clickable node inspector, PDF page jumps, and **Explore in Studio**.
2. **Algorithm Trace** — Pseudocode paired with live variable states across steps. Click any line or variable row to jump to its step, inspect its value history, ask Copilot, or launch an interactive **Experiment**.
3. **Prerequisite Graph** — Directed concept/paper graph highlighting works already marked `Read` in your workspace.
4. **Table → Chart** — Interactive `Recharts` visualizations paired with their underlying data table.
5. **Micro-Simulation** — Interactive sandboxed HTML/SVG/JS widget with sliders to probe core equations and edge cases.
6. **Reviewer 2 Audit** — Critical claim-vs-evidence review highlighting hidden limitations, reproducibility gaps, and questions for the authors.

### Custom Artifacts (`+ New`) & Iterative Refinement
- Click **`+ New`** to create a saved **Interactive Lab**, **Algorithm Trace**, **Architecture Zoom**, **Custom Chart**, or **Micro-Simulation** scoped to the whole paper, a specific section, a figure, or a **PDF Capture**.
- Every artifact is stored in SQLite (`studio_artifacts`) with full **version history**.
- Use the bottom **Refine bar** (e.g. *"Add a slider for λ"*, *"Simplify to 4 blocks"*, *"Test an edge case"*) to iterate without starting over. Undo/redo between versions at any time.
- **Pin to Living Paper** embeds a snapshot of any version beside the section you choose.
- **Export** saves artifacts as standalone **HTML** (web page), **SVG**, **Markdown**, or **JSON**.

### Multi-Paper Studio & SOTA Comparison Matrix
From the left rail of the **Library**:
- **Compare papers** — Generates a cross-paper **State-of-the-Art Comparison Matrix** exportable to Markdown and LaTeX (`\begin{table*}`).
- **Studio across papers** — Builds multi-paper comparison labs, charts, or combined pipelines across up to 8 papers in a project or topic group.

---

## Security of Generated Interactive Content
Every **Micro-Simulation**, **Custom Lab**, and `folia-anim` block renders inside a sandboxed `<iframe sandbox="allow-scripts">` (without `allow-same-origin`) and receives a strict Content Security Policy blocking all outbound network requests.
