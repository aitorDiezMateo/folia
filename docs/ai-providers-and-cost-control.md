# AI Providers & Cost Control

Folia is designed to be **AI-first without blind token spend**. You can mix cloud frontier models, fast local models via Ollama/LM Studio, and live usage monitoring inside **Settings**.

---

## Supported Provider Layers

Open **Settings → AI providers**:

| Layer | Providers | Notes |
|---|---|---|
| **Cloud APIs** | **Anthropic (Claude)**, **OpenAI**, **Google Gemini** | API keys stored locally in `.folia/folia.db` and masked on every read (`••••XXXX`). |
| **Local Models** | **Ollama** (`127.0.0.1:11434`), **LM Studio** (`127.0.0.1:1234/v1`) | Zero API cost, private offline execution. Click **Detect** to auto-discover running local servers and installed models. |
| **BYO-CLI (Experimental)** | `claude -p`, `gemini -p` | Delegates prompts to an already-installed CLI subprocess without storing credentials inside Folia. Usage headers are not available for CLI calls. |

### Recommended Free Local Setup (Ollama)
Pull a lightweight instruction model for `fast` tasks:

```powershell
ollama pull qwen2.5:7b
```

Then in Folia:
1. Open **Settings → AI providers** → click **Detect** → enable **Ollama**.
2. Open **Settings → Models** → click **Use local model for fast tasks**.

Search needs none of this. Folia has its own bilingual search model, which runs on your computer at no cost. The installer includes it, and from source you download it in **Settings → General**. You can also choose a lighter model there, or one from Ollama or OpenAI. How they compare is in [Search Benchmarks](search-benchmarks.md).

---

## Profile-Based Routing & Live Model Catalogs

Open **Settings → Models** to assign each task profile independently (using **live dropdown catalogs** fetched from your connected providers — no manual model ID typing):

- **`fast`** — Metadata extraction, short summaries, suggested questions, EN/ES translations, Discover query planning, and Discover reranking. Ideal for **Ollama** or a fast cloud tier (e.g. Haiku).
- **`balanced`** — Living Paper section rewrites, Copilot Q&A, Architecture Flow, Algorithm Trace, Table → Chart, Micro-Simulation, SOTA Matrix, and Discover landscape synthesis.
- **`frontier`** — Full custom HTML interactive labs (`Studio 2.0 + New`), deep multi-paper synthesis, and demanding Reviewer 2 audits.

> **Tip:** Refreshing model lists queries your *saved* keys/URLs. Save Settings first after entering a new API key, then reopen or click **Refresh models**.

---

## Token & Cost Optimizations Built In

1. **Anthropic Prompt Caching (`cache_control: ephemeral`):** Back-to-back calls on the same paper and model share the canonical paper context, delivering up to ~90% input token savings on cache hits (tracked live in **Usage & savings**).
2. **Adaptive Thinking / Effort Control:** Low-complexity tasks run with thinking disabled or `effort: "low"` on always-thinking Claude models, avoiding wasted reasoning tokens.
3. **Lazy Prerequisites & Deferred Loads:** **In brief** loads concise prerequisite summaries; full explanations (`deep-dive`) are only generated when you click a prerequisite. Notation glossaries and suggested questions also wait until needed in Eco mode.
4. **Short-Section Batching:** Adjacent short sections are rewritten together in a single prompt rather than paying repeated overhead per section.
5. **Search/Replace HTML Patching:** Refining an interactive Studio lab sends compact patches when possible instead of regenerating the entire HTML file.
6. **Budget Modes (`Eco` / `Balanced` / `Auto`):** Available in **Settings → General** and **Settings → Usage & savings**:
   - **Eco:** Automatically prepares 1 section on open, defers optional extras, and minimizes proactive calls.
   - **Balanced** *(default)*: Prepares 2 sections and key visuals progressively.
   - **Auto:** Prepares up to 4 sections eagerly for the richest first read.

---

## Usage Monitoring, Live Rate Limits & Monthly Budget

Open **Settings → Usage & savings** (or click the compact token/cost pill in the top bar, e.g. `99.1k · $0.18`):

- **Time windows:** Inspect tokens, calls, cache hit rate, and estimated USD cost across **`1h` | `5h` | `24h` | `7d` | `30d`**.
- **Breakdown by Operation & Model:** See exact spend per operation (`Copilot chat`, `Discover query plan`, `Section rewrite`, `Architecture flow`, `EN/ES translation`, etc.).
- **Live Provider Rate Limits:** Captures real RPM / ITPM / OTPM / TPM and unified rolling window headers returned by provider APIs (including on `429` responses) with reset timers.
- **Monthly Budget Guardrail:** Set a soft monthly USD budget; the top-bar badge and progress bar highlight once you reach 80% (Folia warns you without blocking calls).

> Costs shown in Folia are estimates based on list prices. Your provider's billing dashboard is always the authoritative figure.
