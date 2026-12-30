# Discover & Academic APIs

**Discover** is Folia's AI-assisted academic paper search engine. It queries real bibliographic registries so the AI **never hallucinates references**, deduplicates results across sources, helps you judge fit, and imports papers straight into any project.

---

## How to Search

Click the **Discover** tab next to **Library** (or press `Ctrl+K` → **Discover papers**):

1. **Choose a destination project** via **Import into** (top right).
2. **Pick a search mode:**
   - **AI Search** *(default)* — Write a natural-language question or conceptual description in English or Spanish (e.g. *"Uso de agentes LLM para el mantenimiento de modelos de predicción a largo plazo"*). Folia's `fast` model decomposes it into core concepts and 1–3 complementary academic queries (exact intersection + adjacent angles), tags each result as **Direct match** or **Related angle**, and writes a grounded brief with an **honest coverage verdict** (`Strong coverage` / `Partial coverage` / `No direct match`), optional gap note, clickable follow-up queries, and a 1-click **Watch this topic** button.
   - **Keyword** — Runs your exact query directly against the selected APIs with zero LLM tokens spent. Clicking any executed query chip also re-runs it in Keyword mode.
   - **Direct DOI / arXiv ID** — Paste a DOI (`10.1016/...`) or arXiv ID (`1706.03762`) to jump straight to the exact record without running AI planning.
3. **Project-aware recommendations:** Before you type a search, Discover shows **Recommended for `<Project>`** — powered by Semantic Scholar multi-paper recommendations, OpenAlex citations, and thematic search, cached for 24h per project library fingerprint and tailored with 4 clickable exploration prompts. Blank starter projects show default examples without spending API quota.
4. **Simultaneous local library co-search:** Every Discover search also looks through your library in parallel, at no cost, surfacing **Already in your library (N)** matches (excluding `References` noise and deduplicated by title) with 1-click **Open** directly to the matching PDF page.
5. **Filter & sort instantaneously:** Use the year presets (`Any` / `1y` / `3y` / `5y` / `From`), **PDF available only**, **Sort** (`Relevance`, `Most cited`, `Most recent`), and source toggles (**OpenAlex**, **Semantic Scholar**, **arXiv**). Filtering and sorting update visible results immediately; click **Re-run with filters** to fetch a fresh full page from the upstream APIs.
6. **Save to review log:** Keeps the words you used, the date and what each source returned in the project's **Review log**. There you decide which papers stay and why, repeat the search months later to see what is new, and export everything for the methods section.
7. **Landscape Synthesis (on demand):** Click **Synthesize results** to generate a grounded Markdown overview covering dominant methods, foundational vs. recent papers, and open research gaps.

---

## Citation Snowballing

Every paper row — whether inside **Discover**, **Library** (compass icon on hover), or **Living Paper** (**Citations & related** link) — supports graph exploration:

- **Cited by** — Queries **OpenAlex primary** sorted by citation count descending (with Semantic Scholar fallback), surfacing seminal follow-up work first.
- **References** — Lists the papers the seed work builds upon (Semantic Scholar primary, OpenAlex fallback).
- **Related** — Uses Semantic Scholar Recommendations (OpenAlex `related_works` fallback).

A breadcrumb bar tracks your traversal (`Search results → Cited by: "Paper A" → References: "Paper B"`) so you can backtrack at any time without losing your original search.

---

## Open Access PDF Download Cascade vs. Paywalls

Before you click **Import**, each result displays its PDF availability:

| Badge | Meaning | What happens on Import |
|---|---|---|
| **`PDF`** | Direct legal Open Access PDF URL found | Downloads and verifies `%PDF`, parses layout & figures, extracts metadata, makes it searchable, and updates `.bib`. |
| **`OA · PDF?`** | Marked Open Access without a direct PDF link | Tries **Unpaywall** (if enabled with a contact email) to locate a legal repository PDF; falls back to `metadata-only` if none is downloadable. |
| **`DOI`** | No public PDF detected (typically paywalled) | Saves verified metadata (`title`, `authors`, `year`, `venue`, `abstract`, `DOI`) tagged `metadata-only`, with a direct link to open the publisher page using your institutional access and an **Attach PDF** button. |

### Download order
1. Direct **arXiv** PDF (`https://arxiv.org/pdf/{id}.pdf`) when an `arxiv_id` is present.
2. Deduplicated PDF URLs from **Semantic Scholar** and **OpenAlex** (bare HTML `doi.org` landing pages are filtered out automatically).
3. Optional **Unpaywall API** lookup by DOI (cached for 7 days).

Folia never scrapes paywalled publishers or bypasses access controls.

---

## Caching & Rate-Limit Etiquette

- **Local SQLite cache (`discover_cache`):** Searches are cached for **24 hours**; citation graphs and Unpaywall lookups are cached for **7 days**. Click the refresh icon next to **Synthesize results** to bypass cache (`force_refresh`).
- **Live library matching:** Even on cache hits, Folia always recalculates `In library · Open` flags against your live destination project.
- **Semantic Scholar throttling:** A shared async limiter spaces requests at `≥ 1.05s` (`≤ 1 req/s`) with exponential backoff respecting `Retry-After` on `429 / 5xx`, and uses minimal `fields` parameters.
- **Graceful degradation:** If one source hits a rate limit or timeout, the remaining sources still return results and a subtle status indicator explains which source had an issue.

---

## Configuring Optional Academic API Keys

Folia works out of the box with no academic keys using public rate limits. To unlock higher quotas and Unpaywall PDF lookup, open **Settings → Academic Search**:

- **OpenAlex API key** — Free key from [openalex.org](https://openalex.org/) for higher daily quotas.
- **Semantic Scholar API key** — Free key from [semanticscholar.org/product/api](https://www.semanticscholar.org/product/api) to avoid shared public rate limits.
- **Crossref / Unpaywall email** — Contact email used for Crossref Polite Pool and Unpaywall lookups.
- **Unpaywall PDF fallback** — Toggle automatic Green OA PDF lookups during import.

All keys are saved locally in `.folia/folia.db` and masked (`••••XXXX`) in API responses and the UI.
