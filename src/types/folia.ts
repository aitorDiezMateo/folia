export type PaperStatus = 'unread' | 'reading' | 'read' | 'cited';
export type LanguageCode = 'en' | 'es';
export type ThemeMode = 'light' | 'dark' | 'system';
export type SettingsTab = 'general' | 'providers' | 'routing' | 'academic' | 'usage' | 'mcp';
export type ReaderViewMode = 'pdf' | 'living' | 'split' | 'studio';
export type StudioTab = 'architecture' | 'algorithm' | 'prereq' | 'table_chart' | 'micro_sim' | 'reviewer2';
export type CopilotAction = 'ask' | 'equation' | 'table';
/** How much Folia writes on its own before the reader asks for it. */
export type TokenBudgetMode = 'eco' | 'balanced' | 'auto';
export type ChatScope = 'full_paper' | 'current_section' | 'visual_crop' | 'topic_group';

export interface Project {
  id: string;
  name: string;
  description: string;
  bib_export_path: string;
  created_at: string;
  paper_count: number;
}

export interface TopicGroup {
  id: string;
  project_id: string;
  name: string;
  color: string;
  is_ai_generated: boolean;
  paper_count: number;
}

export interface Paper {
  id: string;
  project_id: string;
  title: string;
  authors: string[];
  year: number | null;
  doi: string;
  arxiv_id: string;
  venue: string;
  abstract: string;
  csl_json: Record<string, any>;
  file_path: string;
  status: PaperStatus;
  short_summary: string;
  quick_notes: string;
  tags: string[];
  page_count: number;
  ai_language_override: string;
  is_indexed: boolean;
  created_at: string;
  group_ids: string[];
  created_by?: string;
  run_id?: string;
}

export interface PaperSection {
  id: string;
  paper_id: string;
  section_key: string;
  title: string;
  level: number;
  page_start: number;
  page_end: number;
  content: string;
  order_index: number;
}

export interface LivingBlock {
  id: string;
  paper_id: string;
  section_id: string;
  order_index: number;
  block_type: string;
  language: string;
  content: Record<string, any>;
  updated_at: string;
  created_by?: string;
  run_id?: string;
  review_status?: 'accepted' | 'pending' | 'rejected';
}

export interface NormalizedRect {
  /** All values are fractions (0..1) of the page box. */
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface Highlight {
  id: string;
  paper_id: string;
  page_number: number;
  color: string;
  text: string;
  note: string;
  rects: NormalizedRect[];
  category: string;
  created_at: string;
}

export interface CitationChip {
  paper_id: string;
  paper_title: string;
  page_number: number;
  section_title: string;
  chunk_id?: string;
  snippet?: string;
}

export interface ChatMessage {
  id: string;
  paper_id: string | null;
  project_id: string | null;
  scope: ChatScope;
  scope_ref: string;
  role: 'user' | 'assistant';
  content: string;
  citations: CitationChip[];
  visual: Record<string, any> | null;
  created_at: string;
  /** Set locally when the reader stopped the answer before it finished. */
  stopped?: boolean;
}

export interface ChatRequestBody {
  question: string;
  paper_id?: string | null;
  project_id?: string | null;
  scope: ChatScope;
  scope_ref?: string;
  crop_image_base64?: string | null;
  crop_text?: string | null;
  language?: string;
}

export interface ChatStreamMeta {
  provider: string;
  model: string;
  citations: CitationChip[];
}

export interface PaperReference {
  number: number;
  raw: string;
}

export interface UploadItem {
  id: string;
  name: string;
  status: 'uploading' | 'done' | 'error';
  error?: string;
}

export interface ChatRequestBody {
  question: string;
  paper_id?: string | null;
  project_id?: string | null;
  scope: ChatScope;
  scope_ref?: string;
  crop_image_base64?: string | null;
  crop_text?: string | null;
  language?: string;
}

export interface ChatStreamMeta {
  provider: string;
  model: string;
  citations: CitationChip[];
}

export interface PaperReference {
  number: number;
  raw: string;
}

export interface UploadItem {
  id: string;
  name: string;
  status: 'uploading' | 'done' | 'error';
  error?: string;
}

export interface SearchHit {
  chunk_id: string;
  paper_id: string;
  paper_title: string;
  page_number: number;
  section_title: string;
  chunk_type: string;
  content: string;
  score: number;
  window_context: string;
}

export interface VisualCrop {
  imageBase64: string;
  text: string;
  pageNumber: number;
}

export interface NotationEntry {
  symbol: string;
  name: string;
  definition: string;
  page_number: number;
}

export interface SkimmingItem {
  text: string;
  page_number: number;
  section: string;
}

export interface SkimmingLayers {
  objective: SkimmingItem[];
  methodology: SkimmingItem[];
  results: SkimmingItem[];
  limitations: SkimmingItem[];
}

export interface ArchitectureFlowData {
  /** Follow-up edits the model proposes for this visual. */
  suggested_refinements?: string[];
  generated_by?: string;
  title: string;
  nodes: Array<{
    id: string;
    label: string;
    sublabel?: string;
    tensor_shape?: string;
    category?: string;
    page_number?: number;
    explanation?: string;
  }>;
  edges: Array<{
    id: string;
    source: string;
    target: string;
    label?: string;
  }>;
  steps: Array<{
    step_number: number;
    title: string;
    explanation: string;
    active_node_ids: string[];
    active_edge_ids: string[];
    page_number?: number;
  }>;
}

export interface AlgorithmTraceData {
  /** Follow-up edits the model proposes for this visual. */
  suggested_refinements?: string[];
  generated_by?: string;
  title: string;
  toy_input: string;
  pseudocode_lines: string[];
  line_explanations?: Record<string, string>;
  iterations: Array<{
    step: number;
    active_line: number;
    variables: Record<string, any>;
    explanation: string;
  }>;
}

export interface PrerequisiteGraphData {
  /** Follow-up edits the model proposes for this visual. */
  suggested_refinements?: string[];
  generated_by?: string;
  nodes: Array<{
    id: string;
    label: string;
    type: string;
    mastery_hint?: string;
    in_workspace?: boolean;
    is_read?: boolean;
    local_paper_id?: string | null;
  }>;
  edges: Array<{
    id: string;
    source: string;
    target: string;
    relation?: string;
  }>;
}

export interface TableChartData {
  generated_by?: string;
  /** Follow-up edits the model proposes for this visual. */
  suggested_refinements?: string[];
  title: string;
  chart_type: 'bar' | 'line';
  x_key: string;
  series: Array<{ key: string; label: string; color: string }>;
  data: Array<Record<string, any>>;
  insight: string;
}

export interface MicroSimData {
  generated_by?: string;
  /** Follow-up edits the model proposes for this visual. */
  suggested_refinements?: string[];
  title: string;
  description: string;
  html_code: string;
}

export interface CustomLabData {
  generated_by?: string;
  title: string;
  description?: string;
  html_code: string;
  suggested_refinements?: string[];
}

export type StudioArtifactKind = StudioTab | 'custom_lab' | 'algorithm_spec';
export type StudioArtifactScope = 'paper' | 'section' | 'figure' | 'crop' | 'project' | 'group' | 'topic_group';

export interface StudioArtifactVersion {
  version: number;
  instruction: string;
  data: Record<string, any>;
  created_at: string;
}

/** A saved Studio visual. Every refinement appends a version, so earlier ones stay one click away. */
export interface StudioArtifact {
  id: string;
  paper_id: string | null;
  project_id: string | null;
  group_id: string;
  kind: StudioArtifactKind;
  title: string;
  prompt: string;
  scope_type: StudioArtifactScope;
  scope_ref: string;
  language: LanguageCode;
  current_version: number;
  versions: StudioArtifactVersion[];
  pinned_block_id: string;
  created_at: string;
  updated_at: string;
}

export interface CreatePaperArtifactBody {
  kind: StudioArtifactKind;
  title?: string;
  prompt?: string;
  scope_type?: StudioArtifactScope;
  scope_ref?: string;
  crop_text?: string;
  crop_image_base64?: string;
  language?: LanguageCode;
  /** Saves an existing visual as version 1; with `refine_instruction` the answer already holds version 2. */
  initial_data?: Record<string, any>;
  refine_instruction?: string;
}

export interface CreateProjectArtifactBody {
  group_id?: string;
  kind: ProjectArtifactKind;
  title?: string;
  prompt?: string;
  language?: LanguageCode;
}

export type ProjectArtifactKind = 'custom_lab' | 'table_chart' | 'architecture';

/** What another part of the app hands to the Studio composer. */
export interface StudioLaunchDraft {
  kind?: StudioArtifactKind;
  prompt?: string;
  scope_type?: StudioArtifactScope;
  scope_ref?: string;
  crop?: VisualCrop;
  /** Skip the composer and start building straight away. */
  autoRun?: boolean;
  token: number;
}

export interface PaperFigure {
  id: string;
  figure_number: string;
  label: string;
  caption: string;
  page_number: number;
  section_key: string;
  image_url: string;
  width: number;
  height: number;
  explanation: string;
}

/** Studio visuals that the Living Paper can also show beside the text they explain. */
export type VisualPlanKind = 'architecture' | 'algorithm' | 'table_chart' | 'micro_sim';

export interface VisualPlanSlot {
  slot_id: string;
  section_key: string;
  kind: VisualPlanKind;
  label: string;
  topic?: string;
  cached: boolean;
  data: Record<string, any> | null;
}

export interface VisualPlanData {
  generated_by?: string;
  slots: VisualPlanSlot[];
}

export interface UsageTotals {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cache_creation_tokens: number;
  cache_read_tokens: number;
  /** 0..1 */
  cache_hit_rate: number;
  estimated_cost_usd: number;
}

export interface UsageByOperation {
  operation: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  estimated_cost_usd: number;
}

export interface UsageByModel {
  provider: string;
  model: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost_usd: number;
}

export interface UsageRecentItem {
  id: string;
  paper_id: string;
  operation: string;
  provider: string;
  model: string;
  profile: string;
  input_tokens: number;
  output_tokens: number;
  cache_creation_tokens: number;
  cache_read_tokens: number;
  estimated_cost_usd: number;
  created_at: string;
}

export interface UsageWindowBucket {
  calls: number;
  tokens: number;
  estimated_cost_usd: number;
}

export interface RateLimitWindow {
  name: string;
  /** Share of the allowance already used, as the provider reports it. */
  utilization: number | null;
  reset: string;
  status: string;
}

/** The limits a provider sent with its latest answer. */
export interface ProviderRateLimits {
  model?: string;
  updated_at?: string;
  requests_limit?: number | null;
  requests_remaining?: number | null;
  requests_reset?: string;
  input_tokens_limit?: number | null;
  input_tokens_remaining?: number | null;
  input_tokens_reset?: string;
  output_tokens_limit?: number | null;
  output_tokens_remaining?: number | null;
  output_tokens_reset?: string;
  tokens_limit?: number | null;
  tokens_remaining?: number | null;
  tokens_reset?: string;
  windows?: RateLimitWindow[];
}

export interface UsageByProvider {
  provider: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  cache_creation_tokens: number;
  cache_read_tokens: number;
  estimated_cost_usd: number;
  windows: Record<'h1' | 'h5' | 'h24' | 'd7' | 'd30', UsageWindowBucket>;
  rate_limits: ProviderRateLimits | null;
}

export interface UsageSummary {
  totals: UsageTotals;
  by_operation: UsageByOperation[];
  by_model: UsageByModel[];
  recent: UsageRecentItem[];
  /** The fields below are missing when the sidecar is older than the UI. */
  by_provider?: UsageByProvider[];
  by_actor?: Array<{
    actor_type: string;
    calls: number;
    input_tokens: number;
    output_tokens: number;
    estimated_cost_usd: number;
  }>;
  rate_limits?: Record<string, ProviderRateLimits>;
  /** Last 30 days, whatever window was asked for. */
  month_cost_usd?: number;
  /** 0 means no limit. */
  monthly_budget_usd?: number;
}

export interface ProviderModelOption {
  id: string;
  label: string;
  input_per_mtok: number;
  output_per_mtok: number;
  free: boolean;
}

export interface ProviderCatalogEntry {
  source: 'live' | 'fallback' | 'offline';
  error: string;
  models: ProviderModelOption[];
}

export interface ProviderModelsCatalog {
  providers: Record<string, ProviderCatalogEntry>;
  embedding_models: Record<string, string[]>;
}

export interface SotaMatrixData {
  columns: string[];
  rows: string[][];
  synthesis: string;
  markdown_table: string;
  latex_table: string;
}

export interface InlineCitationCardData {
  found: boolean;
  in_workspace: boolean;
  local_paper_id: string | null;
  local_status: string | null;
  title: string;
  authors: string[];
  year: number | null;
  venue: string;
  tldr: string;
  url: string;
  ref_number?: number | null;
  raw_reference?: string;
}

export interface ReviewerAuditData {
  /** Follow-up edits the model proposes for this visual. */
  suggested_refinements?: string[];
  overall_verdict: string;
  claim_vs_evidence?: Array<{
    claim: string;
    evidence: string;
    alignment: string;
    critique: string;
    page_number?: number;
  }>;
  hidden_limitations?: string[];
  reproducibility_gaps?: string[];
  questions_for_authors?: string[];
  generated_by?: string;
}

export type DiscoverSource = 'openalex' | 'semantic_scholar' | 'arxiv';
export type DiscoverSort = 'relevance' | 'citations' | 'recent';
export type DiscoverGraphRelation = 'citations' | 'references' | 'related';
export type DiscoverPdfStatus = 'direct' | 'unpaywall_possible' | 'paywall';
export type DiscoverCoverage = 'high' | 'partial' | 'none';
export type DiscoverMatchType = 'direct' | 'adjacent';
export type DiscoverReasonKind = 'builds_on' | 'fills_gap' | 'seminal' | 'recent_advance';

export interface DiscoverCandidate {
  candidate_id: string;
  title: string;
  authors: string[];
  year: number | null;
  venue: string;
  doi: string;
  arxiv_id: string;
  s2_paper_id: string;
  openalex_id: string;
  abstract: string;
  tldr: string;
  citation_count: number;
  url: string;
  open_access: boolean;
  pdf_urls: string[];
  pdf_status: DiscoverPdfStatus;
  sources: DiscoverSource[];
  in_library: boolean;
  library_paper_id: string | null;
  relevance_score: number | null;
  why_relevant: string;
  match_type?: DiscoverMatchType | null;
  reason_kind?: DiscoverReasonKind | null;
  /** Sentences of the full text that match the search, when Semantic Scholar has them. */
  passages?: Array<{ text: string; section: string }>;
}

export interface DiscoverAssessment {
  coverage: DiscoverCoverage;
  summary: string;
  gap_note: string;
  follow_up_queries: string[];
  direct_count: number;
  adjacent_count: number;
  generated_by: string;
}

export interface DiscoverLocalMatch {
  paper_id: string;
  title: string;
  year: number | null;
  project_id: string;
  project_name: string;
  section_title: string;
  page_number: number;
  snippet: string;
  score: number;
}

export interface DiscoverSearchRequest {
  query: string;
  mode: 'ai' | 'keyword';
  project_id?: string | null;
  sources?: DiscoverSource[];
  year_from?: number | null;
  year_to?: number | null;
  open_access_only?: boolean;
  sort?: DiscoverSort;
  limit?: number;
  rerank?: boolean;
  language?: LanguageCode;
  force_refresh?: boolean;
}

export interface DiscoverPlan {
  queries: string[];
  concepts?: string[];
  year_from: number | null;
  year_to: number | null;
  open_access_only: boolean;
  intent_summary: string;
  generated_by: string;
}

export interface DiscoverSourceStatus {
  status: 'ok' | 'rate_limited' | 'timeout' | 'error' | 'skipped';
  count: number;
  message: string;
}

export interface DiscoverSearchResponse {
  query: string;
  mode: 'ai' | 'keyword';
  cached: boolean;
  plan: DiscoverPlan | null;
  source_status: Record<string, DiscoverSourceStatus>;
  candidates: DiscoverCandidate[];
  total_before_dedup: number;
  reranked_by: string;
  assessment?: DiscoverAssessment | null;
  local_matches?: DiscoverLocalMatch[];
}

export interface DiscoverRecommendationsResponse {
  project_id: string;
  project_name: string;
  mode: 'starter' | 'library_seeds' | 'project_profile';
  seed_count: number;
  theme_summary: string;
  suggested_queries: string[];
  candidates: DiscoverCandidate[];
  source_status: Record<string, DiscoverSourceStatus>;
  cached: boolean;
  generated_by: string;
}

export interface DiscoverGraphRequest {
  paper_ref?: string;
  library_paper_id?: string | null;
  title?: string;
  relation: DiscoverGraphRelation;
  project_id?: string | null;
  limit?: number;
  force_refresh?: boolean;
}

export interface DiscoverGraphResponse {
  seed: {
    title: string;
    doi: string;
    arxiv_id: string;
    s2_paper_id: string;
    openalex_id: string;
  };
  relation: DiscoverGraphRelation;
  source: string;
  cached: boolean;
  candidates: DiscoverCandidate[];
  warning: string;
}

export interface DiscoverImportResponse {
  paper: Paper;
  pdf_downloaded: boolean;
  pdf_source: 'arxiv' | 'semantic_scholar' | 'openalex' | 'unpaywall' | 'none';
  already_existed: boolean;
}

export interface DiscoverSeed {
  library_paper_id?: string | null;
  paper_ref?: string;
  title: string;
  doi?: string;
  arxiv_id?: string;
  relation: DiscoverGraphRelation;
  token: number;
}

// ---------- Agent Infrastructure ----------
export type AgentScope = 'read' | 'discover' | 'write' | 'spend_llm';
export type AgentRunStatus =
  | 'queued'
  | 'running'
  | 'paused_for_approval'
  | 'completed'
  | 'failed'
  | 'cancelled';
export type AgentRunKind =
  | 'literature_survey'
  | 'batch_ingest'
  | 'paper_deep_analysis'
  | 'sota_synthesis'
  | 'claim_verification'
  | 'watcher_sweep'
  | 'algorithm_spec';

export interface AgentToken {
  id: string;
  name: string;
  token_prefix: string;
  scopes: AgentScope[];
  daily_budget_usd: number;
  created_at: string;
  last_used_at: string;
  revoked_at: string;
}

export interface AgentTokenCreated extends AgentToken {
  token: string;
}

export interface AgentAuditEntry {
  id: string;
  actor_type: string;
  actor_name: string;
  run_id: string;
  action: string;
  target_type: string;
  target_id: string;
  summary: string;
  payload: Record<string, any>;
  created_at: string;
}

export interface PendingReviewItem {
  target_type: 'living_block' | 'studio_artifact';
  target_id: string;
  paper_id: string;
  paper_title: string;
  kind: string;
  title: string;
  preview: string;
  created_by: string;
  run_id: string;
  created_at: string;
}

export interface AgentRun {
  id: string;
  kind: AgentRunKind;
  goal: string;
  project_id: string;
  paper_id: string;
  actor_name: string;
  status: AgentRunStatus;
  requires_approval: boolean;
  approval_prompt: string;
  budget_usd_limit: number;
  budget_usd_spent: number;
  params: Record<string, any>;
  checkpoint: Record<string, any>;
  result: Record<string, any>;
  error_message: string;
  created_at: string;
  started_at: string;
  finished_at: string;
  updated_at: string;
}

export interface AgentEvent {
  id: string;
  run_id: string;
  seq: number;
  event_type: string;
  message: string;
  data: Record<string, any>;
  created_at: string;
}

export interface LiteratureWatcher {
  id: string;
  project_id: string;
  name: string;
  query: string;
  sources: string[];
  seed_paper_id: string;
  interval_hours: number;
  enabled: boolean;
  auto_import: boolean;
  last_run_at: string;
  last_result: Record<string, any>;
  created_at: string;
}

export interface AlgorithmSpecData {
  algorithm_name: string;
  summary: string;
  problem_formulation: string;
  inputs: string[];
  outputs: string[];
  equations: Array<{ latex: string; meaning: string; section_key?: string; page?: number | null }>;
  pseudocode_steps: Array<{ step: number; title: string; detail: string; equation_ref?: string }>;
  hyperparameters: Array<{ name: string; value: string; range?: string; source_note?: string }>;
  datasets: Array<{ name: string; split?: string; metrics?: string[] }>;
  baselines: Array<{ name: string; reported_result: string }>;
  python_skeleton: string;
  validation_tests: string[];
  citations: Array<{ section_key?: string; page?: number | null; note: string }>;
  generated_by: string;
  artifact_id?: string;
}

/* ---------- Search index ---------- */

export interface SearchModel {
  id: string;
  label: string;
  license: string;
  source: string;
  size_bytes: number;
  installed: boolean;
}

export interface SearchIndexStatus {
  provider: 'local' | 'ollama' | 'openai' | 'none';
  model_key: string;
  ready: boolean;
  /** Why search has no vectors: `not_installed`, `missing_api_key` or `disabled`. */
  reason: string;
  mode: 'semantic' | 'fulltext';
  vectors_done: number;
  vectors_total: number;
  outdated_papers: number;
  last_error: string;
  download: { model: string; running: boolean; done_bytes: number; total_bytes: number; error: string };
  models: SearchModel[];
}

/* ---------- Agent apps ---------- */

export interface McpInfo {
  server_name: string;
  tools: string[];
  resources: string[];
  prompts: string[];
  streamable_http_url: string;
  /** Why Folia cannot say how to start its own server; empty when it can. */
  problem: string;
  config_snippet: Record<string, unknown>;
  http_config_snippet: Record<string, unknown>;
  has_extension: boolean;
}

export interface McpClientApp {
  id: string;
  name: string;
  file: string;
  problem: string;
  status: 'connected' | 'outdated' | 'available' | 'not_installed';
}

/* ---------- Paper alerts ---------- */

export type PaperAlertKind =
  | 'retraction'
  | 'partial_retraction'
  | 'withdrawal'
  | 'removal'
  | 'expression_of_concern'
  | 'correction'
  | 'new_version';

/** Something the reader wrote that leans on the text that changed. */
export interface AffectedNote {
  type: 'highlight' | 'note' | 'table_cell';
  id: string;
  page: number | null;
  quote: string;
  note: string;
  change?: 'gone' | 'moved';
  new_page?: number;
}

export interface PaperAlert {
  id: string;
  paper_id: string;
  paper_title: string;
  project_id: string;
  kind: PaperAlertKind;
  serious: boolean;
  ref: string;
  url?: string;
  date?: string;
  have_version?: number;
  latest_version?: number;
  compared?: boolean;
  affected?: AffectedNote[];
  affected_total?: number;
  created_at: string;
}

/* ---------- Review log ---------- */

export type ReviewDecisionKind = 'include' | 'exclude' | 'maybe';
export type ReviewStage = 'title' | 'abstract' | 'full_text';

export interface ReviewWork {
  key: string;
  title: string;
  year: number | null;
  identifier: string;
  paper_id: string | null;
}

export interface ReviewDecision extends ReviewWork {
  decision: ReviewDecisionKind;
  reason: string;
  stage: ReviewStage;
  created_by: string;
  updated_at: string;
}

export interface ReviewSearch {
  id: string;
  query: string;
  params: Record<string, unknown>;
  sources: Record<string, { status: string; count: number }>;
  result_count: number;
  /** Works that no earlier search of the project had shown. */
  new_count: number;
  repeats: string;
  created_by: string;
  created_at: string;
  warning?: string;
}

export interface ReviewLog {
  project_id: string;
  counts: Record<'searches' | 'results' | 'unique' | 'undecided' | ReviewDecisionKind, number>;
  searches: ReviewSearch[];
  decisions: ReviewDecision[];
  undecided: ReviewWork[];
}

/* ---------- Extraction tables ---------- */

export interface ExtractionTableSummary {
  id: string;
  title: string;
  columns: string[];
  papers: number;
  cells: number;
  filled: number;
  created_by: string;
  updated_at: string;
}

export interface ExtractionColumn {
  key: string;
  label: string;
  question: string;
}

export interface ExtractionCell {
  value: string;
  quote: string;
  page: number | null;
  /** `quoted`: a literal quote of the paper backs it. `by_hand`: the reader typed it. */
  status: 'quoted' | 'by_hand' | 'not_reported';
  created_by: string;
}

export interface ExtractionRow {
  paper_id: string;
  title: string;
  authors: string[];
  year: number | null;
  bibtex_key: string;
  cells: Record<string, ExtractionCell>;
}

export interface ExtractionTable {
  id: string;
  project_id: string;
  title: string;
  columns: ExtractionColumn[];
  rows: ExtractionRow[];
  created_by: string;
  updated_at: string;
}
