import i18n from '../i18n';
import { isDesktopApp } from './platform';
import type {
  AgentAuditEntry,
  AgentEvent,
  AgentRun,
  AgentRunKind,
  AgentScope,
  AgentToken,
  AgentTokenCreated,
  AlgorithmSpecData,
  AlgorithmTraceData,
  ArchitectureFlowData,
  ChatMessage,
  ChatRequestBody,
  ChatStreamMeta,
  CreatePaperArtifactBody,
  CreateProjectArtifactBody,
  DiscoverCandidate,
  DiscoverGraphRequest,
  DiscoverGraphResponse,
  DiscoverImportResponse,
  DiscoverRecommendationsResponse,
  DiscoverSearchRequest,
  DiscoverSearchResponse,
  DiscoverSourceStatus,
  ExtractionTable,
  ExtractionTableSummary,
  Highlight,
  InlineCitationCardData,
  LanguageCode,
  LiteratureWatcher,
  LivingBlock,
  McpClientApp,
  McpInfo,
  MicroSimData,
  NormalizedRect,
  NotationEntry,
  Paper,
  PaperAlert,
  PaperFigure,
  PaperReference,
  PaperSection,
  PendingReviewItem,
  PrerequisiteGraphData,
  Project,
  ProviderModelsCatalog,
  ReviewDecision,
  ReviewLog,
  ReviewSearch,
  ReviewerAuditData,
  SearchHit,
  SearchIndexStatus,
  SkimmingLayers,
  SotaMatrixData,
  StudioArtifact,
  TableChartData,
  TopicGroup,
  UsageSummary,
  VisualPlanData,
} from '../types/folia';

const API_BASE =
  (import.meta.env.VITE_API_BASE as string | undefined) ||
  // Tauri serves the app from tauri://localhost, except on Windows, where it is http://tauri.localhost.
  (typeof window !== 'undefined' &&
  (window.location.protocol === 'tauri:' || window.location.hostname === 'tauri.localhost')
    ? 'http://127.0.0.1:8765'
    : '');

export class ApiError extends Error {
  status: number;
  /** Set by the endpoints that name their errors, so the UI can say them in the reader's language. */
  code: string;
  constructor(message: string, status: number, code = '') {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
  }
}

/** True when the running sidecar predates an endpoint the UI knows about. */
export const isMissingEndpoint = (err: unknown): boolean =>
  err instanceof ApiError && (err.status === 404 || err.status === 405);

async function toApiError(resp: Response): Promise<ApiError> {
  const text = await resp.text().catch(() => '');
  let message = text;
  let code = '';
  try {
    const detail = JSON.parse(text)?.detail;
    if (typeof detail === 'string') message = detail;
    else if (detail?.error?.message) {
      message = [detail.error.message, detail.error.suggested_fix].filter(Boolean).join(' ');
      code = detail.error.code || '';
    }
    else if (Array.isArray(detail) && detail[0]?.msg) message = detail[0].msg;
  } catch {
    // Not JSON: keep the raw body.
  }
  return new ApiError(message.slice(0, 240) || `HTTP ${resp.status}`, resp.status, code);
}

/**
 * The desktop window opens several seconds before its bundled service does. Until the service answers for the first
 * time, a refused connection means "still starting" and nothing was received, so any request is safe to send again.
 */
const startupDeadline = isDesktopApp ? Date.now() + 60_000 : 0;
let connected = false;

/** The browser's own message for a lost connection is in English and says nothing useful, so it gets ours. */
async function reach(path: string, init?: RequestInit): Promise<Response> {
  for (;;) {
    try {
      const resp = await fetch(`${API_BASE}${path}`, init);
      connected = true;
      return resp;
    } catch (err) {
      if (!(err instanceof TypeError)) throw err;
      if (connected || Date.now() >= startupDeadline) throw new ApiError(i18n.t('app.connectionLost'), 0);
      await new Promise((resolve) => setTimeout(resolve, 400));
    }
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await reach(path, {
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { 'Content-Type': 'application/json' }),
      ...(init?.headers || {}),
    },
  });
  if (!resp.ok) throw await toApiError(resp);
  const ct = resp.headers.get('content-type') || '';
  if (ct.includes('application/json')) {
    return (await resp.json()) as T;
  }
  return (await resp.text()) as unknown as T;
}

const inflight = new Map<string, Promise<unknown>>();

/** Share one in-flight generation between concurrent callers (StrictMode remounts, quick tab switches). */
export function shareInflight<T>(key: string, run: () => Promise<T>): Promise<T> {
  const existing = inflight.get(key) as Promise<T> | undefined;
  if (existing) return existing;
  const started = run().finally(() => inflight.delete(key));
  inflight.set(key, started);
  return started;
}

/** Incremental Server-Sent Events reader; tolerates events split across network chunks. */
async function readEventStream(
  body: ReadableStream<Uint8Array>,
  onEvent: (event: string, data: string) => void
): Promise<void> {
  const reader = body.getReader();
  const decoder = new TextDecoder();
  let buffer = '';
  let event = 'message';
  let data: string[] = [];

  const takeLine = (raw: string) => {
    const line = raw.endsWith('\r') ? raw.slice(0, -1) : raw;
    if (line === '') {
      if (data.length) onEvent(event, data.join('\n'));
      event = 'message';
      data = [];
      return;
    }
    if (line.startsWith(':')) return; // keep-alive comment
    const sep = line.indexOf(':');
    const field = sep === -1 ? line : line.slice(0, sep);
    let value = sep === -1 ? '' : line.slice(sep + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'event') event = value;
    else if (field === 'data') data.push(value);
  };

  const drain = () => {
    let nl = buffer.indexOf('\n');
    while (nl !== -1) {
      takeLine(buffer.slice(0, nl));
      buffer = buffer.slice(nl + 1);
      nl = buffer.indexOf('\n');
    }
  };

  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      drain();
    }
    buffer += decoder.decode();
    drain();
    if (buffer) takeLine(buffer);
    takeLine('');
  } finally {
    reader.cancel().catch(() => {});
  }
}

export interface ChatStreamHandlers {
  onUser?: (msg: ChatMessage) => void;
  onMeta?: (meta: ChatStreamMeta) => void;
  onDelta: (delta: string) => void;
  onDone: (msg: ChatMessage) => void;
}

/** Resolves after `done`; rejects on `error` events, truncated streams and aborts. */
async function streamChat(body: ChatRequestBody, handlers: ChatStreamHandlers, signal?: AbortSignal): Promise<void> {
  const resp = await reach('/api/chat/stream', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'text/event-stream' },
    body: JSON.stringify(body),
    signal,
  });
  if (!resp.ok || !resp.body) throw await toApiError(resp);

  let finished = false;
  let failure: string | null = null;
  await readEventStream(resp.body, (event, raw) => {
    if (finished || failure) return;
    let data: any;
    try {
      data = JSON.parse(raw);
    } catch {
      return; // e.g. a non-JSON ping
    }
    if (event === 'user') handlers.onUser?.(data);
    else if (event === 'meta') handlers.onMeta?.(data);
    else if (event === 'delta') handlers.onDelta(data.delta ?? '');
    else if (event === 'done') {
      finished = true;
      handlers.onDone(data);
    } else if (event === 'error') failure = data.error || 'The model returned an error.';
  });
  if (failure) throw new Error(failure);
  if (!finished) throw new Error('The answer was cut off before it finished.');
}

export const api = {
  baseUrl: API_BASE,
  pdfUrl: (paperId: string, version = 0) =>
    `${API_BASE}/api/papers/${paperId}/pdf${version ? `?v=${version}` : ''}`,

  /** Absolute URL for a file the backend serves by path, such as a figure image. */
  assetUrl: (path: string, version = 0) => {
    if (!path || /^(?:https?|data|blob):/i.test(path)) return path;
    const url = `${API_BASE.replace(/\/+$/, '')}/${path.replace(/^\/+/, '')}`;
    return version ? `${url}${url.includes('?') ? '&' : '?'}v=${version}` : url;
  },

  health: () => request<{ status: string; version: string; db_path: string }>('/api/health'),

  // Projects
  listProjects: () => request<Project[]>('/api/projects'),
  createProject: (body: { name: string; description?: string; bib_export_path?: string }) =>
    request<Project>('/api/projects', { method: 'POST', body: JSON.stringify(body) }),
  updateProject: (id: string, body: Partial<Project>) =>
    request<Project>(`/api/projects/${id}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteProject: (id: string) => request<{ deleted: boolean }>(`/api/projects/${id}`, { method: 'DELETE' }),
  exportProjectBib: (id: string) => request<string>(`/api/projects/${id}/bib`),
  generateSotaMatrix: (projectId: string, body: { paper_ids?: string[]; group_id?: string | null; language?: string }) =>
    request<SotaMatrixData>(`/api/projects/${projectId}/sota-matrix`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Topic Groups
  listGroups: (projectId: string) => request<TopicGroup[]>(`/api/projects/${projectId}/groups`),
  createGroup: (projectId: string, body: { name: string; color?: string }) =>
    request<TopicGroup>(`/api/projects/${projectId}/groups`, { method: 'POST', body: JSON.stringify(body) }),
  deleteGroup: (groupId: string) => request<{ deleted: boolean }>(`/api/groups/${groupId}`, { method: 'DELETE' }),
  autoGroupProject: (projectId: string) =>
    request<TopicGroup[]>(`/api/projects/${projectId}/auto-group`, { method: 'POST' }),

  // Papers
  listPapers: (params?: { project_id?: string; group_id?: string; status?: string }) => {
    const qs = new URLSearchParams();
    if (params?.project_id) qs.set('project_id', params.project_id);
    if (params?.group_id) qs.set('group_id', params.group_id);
    if (params?.status && params.status !== 'all') qs.set('status', params.status);
    const q = qs.toString();
    return request<Paper[]>(`/api/papers${q ? `?${q}` : ''}`);
  },
  uploadPaper: (projectId: string, file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    fd.append('resolve_remote', 'true');
    return request<Paper>(`/api/projects/${projectId}/papers/upload`, { method: 'POST', body: fd });
  },
  /** Replaces the PDF behind an existing paper; the backend re-parses and re-indexes it. */
  attachPdf: (paperId: string, file: File) => {
    const fd = new FormData();
    fd.append('file', file);
    return request<Paper>(`/api/papers/${paperId}/attach-pdf`, { method: 'POST', body: fd });
  },
  importPaperByIdentifier: (projectId: string, identifier: string) =>
    request<Paper>(`/api/projects/${projectId}/papers/import-identifier`, {
      method: 'POST',
      body: JSON.stringify({ identifier }),
    }),
  getPaper: (paperId: string) => request<Paper>(`/api/papers/${paperId}`),
  updatePaper: (paperId: string, body: Record<string, any>) =>
    request<Paper>(`/api/papers/${paperId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deletePaper: (paperId: string) => request<{ deleted: boolean }>(`/api/papers/${paperId}`, { method: 'DELETE' }),
  listSections: (paperId: string) => request<PaperSection[]>(`/api/papers/${paperId}/sections`),
  listReferences: (paperId: string) =>
    request<{ references: PaperReference[] }>(`/api/papers/${paperId}/references`),
  listFigures: (paperId: string, language?: string) =>
    request<{ figures: PaperFigure[] }>(
      `/api/papers/${paperId}/figures${language ? `?language=${encodeURIComponent(language)}` : ''}`
    ),
  getSuggestedQuestions: (paperId: string) =>
    request<{ questions: string[] }>(`/api/papers/${paperId}/suggested-questions`),
  lookupCitationCard: (paperId: string, opts: { ref_number?: number; query?: string }) => {
    const qs = new URLSearchParams();
    if (opts.ref_number != null) qs.set('ref_number', String(opts.ref_number));
    if (opts.query) qs.set('query', opts.query);
    return request<InlineCitationCardData>(`/api/papers/${paperId}/citation-card?${qs.toString()}`);
  },

  // Living Paper Blocks & Comprehension
  listBlocks: (paperId: string, language?: string) =>
    request<LivingBlock[]>(`/api/papers/${paperId}/blocks${language ? `?language=${language}` : ''}`),
  createBlock: (
    paperId: string,
    body: { section_id?: string; block_type: string; language: string; content: Record<string, any> }
  ) => request<LivingBlock>(`/api/papers/${paperId}/blocks`, { method: 'POST', body: JSON.stringify(body) }),
  updateBlock: (blockId: string, body: { content?: Record<string, any>; order_index?: number }) =>
    request<LivingBlock>(`/api/blocks/${blockId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteBlock: (blockId: string) => request<{ deleted: boolean }>(`/api/blocks/${blockId}`, { method: 'DELETE' }),

  generatePreReading: (
    paperId: string,
    body: { language?: string; preserve_english_terms?: boolean; force?: boolean } = {}
  ) => request<LivingBlock>(`/api/papers/${paperId}/pre-reading`, { method: 'POST', body: JSON.stringify(body) }),

  /** Writes the long explanation of one prerequisite; the backend also stores it in the pre-reading block. */
  generatePrerequisiteDeepDive: (
    paperId: string,
    prereqId: string,
    body: { language?: string; preserve_english_terms?: boolean; force?: boolean } = {}
  ) =>
    request<{ prereq_id: string; deep_dive_markdown: string; generated_by?: string }>(
      `/api/papers/${paperId}/prerequisites/${encodeURIComponent(prereqId)}/deep-dive`,
      { method: 'POST', body: JSON.stringify(body) }
    ),

  generateSectionEasyRead: (
    paperId: string,
    sectionKey: string,
    body: { language?: string; preserve_english_terms?: boolean; force?: boolean } = {}
  ) =>
    request<LivingBlock>(`/api/papers/${paperId}/sections/${sectionKey}/easy-read`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  prepareSections: (
    paperId: string,
    body: { language?: string; preserve_english_terms?: boolean; section_keys?: string[] } = {}
  ) =>
    request<LivingBlock[]>(`/api/papers/${paperId}/prepare-sections`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  equationBreakdown: (
    paperId: string,
    body: {
      equation_text: string;
      context_text?: string;
      image_base64?: string;
      language?: string;
      pin?: boolean;
      section_id?: string;
    }
  ) =>
    request<{ result: Record<string, any>; pinned_block: LivingBlock | null }>(
      `/api/papers/${paperId}/equation-breakdown`,
      { method: 'POST', body: JSON.stringify(body) }
    ),

  tableFigureExplain: (
    paperId: string,
    body: { snippet: string; kind?: string; image_base64?: string; language?: string; pin?: boolean; section_id?: string }
  ) =>
    request<{ result: Record<string, any>; pinned_block: LivingBlock | null }>(`/api/papers/${paperId}/table-figure`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  notationGlossary: (paperId: string, body: { language?: string; force?: boolean } = {}) =>
    request<{ entries: NotationEntry[] }>(`/api/papers/${paperId}/notation-glossary`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  skimmingLayers: (paperId: string, body: { language?: string; force?: boolean } = {}) =>
    request<SkimmingLayers>(`/api/papers/${paperId}/skimming-layers`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  reviewer2Audit: (paperId: string, body: { language?: string; force?: boolean } = {}) =>
    request<ReviewerAuditData>(`/api/papers/${paperId}/reviewer2`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Visualizations
  /** Which visuals belong beside which sections, with the data of those already generated. */
  getVisualPlan: (paperId: string, body: { language?: string; force?: boolean } = {}) =>
    request<VisualPlanData>(`/api/papers/${paperId}/visual-plan`, { method: 'POST', body: JSON.stringify(body) }),
  vizArchitectureFlow: (paperId: string, body: { language?: string; force?: boolean } = {}) =>
    request<ArchitectureFlowData>(`/api/papers/${paperId}/visualizations/architecture-flow`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  vizAlgorithmTrace: (paperId: string, body: { language?: string; force?: boolean } = {}) =>
    request<AlgorithmTraceData>(`/api/papers/${paperId}/visualizations/algorithm-trace`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  vizPrerequisiteGraph: (paperId: string, body: { language?: string; force?: boolean } = {}) =>
    request<PrerequisiteGraphData>(`/api/papers/${paperId}/visualizations/prerequisite-graph`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  vizTableChart: (paperId: string, body: { table_text?: string; language?: string; force?: boolean } = {}) =>
    request<TableChartData>(`/api/papers/${paperId}/visualizations/table-chart`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  vizMicroSim: (paperId: string, body: { topic?: string; language?: string; force?: boolean } = {}) =>
    request<MicroSimData>(`/api/papers/${paperId}/visualizations/micro-sim`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Studio artifacts
  listPaperArtifacts: (paperId: string) => request<StudioArtifact[]>(`/api/papers/${paperId}/studio/artifacts`),
  createPaperArtifact: (paperId: string, body: CreatePaperArtifactBody) =>
    request<StudioArtifact>(`/api/papers/${paperId}/studio/artifacts`, { method: 'POST', body: JSON.stringify(body) }),
  /** Appends a version and makes it the current one. */
  refineArtifact: (artifactId: string, body: { instruction: string; language?: string }) =>
    request<StudioArtifact>(`/api/studio/artifacts/${artifactId}/refine`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  updateArtifact: (artifactId: string, body: { title?: string; current_version?: number }) =>
    request<StudioArtifact>(`/api/studio/artifacts/${artifactId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteArtifact: (artifactId: string) =>
    request<{ deleted: boolean }>(`/api/studio/artifacts/${artifactId}`, { method: 'DELETE' }),
  /** `section_id` is the section key, the same value Living Paper blocks carry. */
  pinArtifact: (artifactId: string, body: { section_id: string }) =>
    request<{ artifact: StudioArtifact; block: LivingBlock }>(`/api/studio/artifacts/${artifactId}/pin`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  listProjectArtifacts: (projectId: string, groupId?: string | null) =>
    request<StudioArtifact[]>(
      `/api/projects/${projectId}/studio/artifacts${groupId ? `?group_id=${encodeURIComponent(groupId)}` : ''}`
    ),
  createProjectArtifact: (projectId: string, body: CreateProjectArtifactBody) =>
    request<StudioArtifact>(`/api/projects/${projectId}/studio/artifacts`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),

  // Highlights
  listHighlights: (paperId: string) => request<Highlight[]>(`/api/papers/${paperId}/highlights`),
  createHighlight: (
    paperId: string,
    body: {
      page_number: number;
      color?: string;
      text: string;
      note?: string;
      rects?: NormalizedRect[];
      category?: string;
    }
  ) => request<Highlight>(`/api/papers/${paperId}/highlights`, { method: 'POST', body: JSON.stringify(body) }),
  updateHighlight: (highlightId: string, body: { color?: string; note?: string }) =>
    request<Highlight>(`/api/highlights/${highlightId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteHighlight: (highlightId: string) =>
    request<{ deleted: boolean }>(`/api/highlights/${highlightId}`, { method: 'DELETE' }),

  // Search & Chat
  hybridSearch: (body: {
    query: string;
    project_id?: string | null;
    paper_id?: string | null;
    group_id?: string | null;
    top_k?: number;
  }) => request<SearchHit[]>('/api/search', { method: 'POST', body: JSON.stringify(body) }),

  listChat: (paperId: string) => request<ChatMessage[]>(`/api/papers/${paperId}/chat`),
  clearChat: (paperId: string) => request<{ cleared: boolean }>(`/api/papers/${paperId}/chat`, { method: 'DELETE' }),
  streamChat,
  /** Keeps what was streamed before the reader pressed Stop, so a reload does not show an unanswered question. */
  savePartialChat: (
    paperId: string,
    body: Pick<ChatMessage, 'content' | 'citations' | 'scope' | 'scope_ref'>
  ) => request<ChatMessage>(`/api/papers/${paperId}/chat/partial`, { method: 'POST', body: JSON.stringify(body) }),

  pinQAToPaper: (
    paperId: string,
    body: { question: string; answer: string; section_id?: string; citations?: any[]; language?: string }
  ) => request<LivingBlock>(`/api/papers/${paperId}/pin-qa`, { method: 'POST', body: JSON.stringify(body) }),

  // Discover
  discoverSearch: (body: DiscoverSearchRequest) =>
    request<DiscoverSearchResponse>('/api/discover/search', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  discoverGraph: (body: DiscoverGraphRequest) =>
    request<DiscoverGraphResponse>('/api/discover/graph', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  discoverSynthesize: (body: { query: string; candidates: DiscoverCandidate[]; language?: LanguageCode }) =>
    request<{ markdown: string; generated_by: string }>('/api/discover/synthesize', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  importDiscoverPaper: (projectId: string, candidate: DiscoverCandidate) =>
    request<DiscoverImportResponse>(`/api/projects/${projectId}/papers/import-discover`, {
      method: 'POST',
      body: JSON.stringify({ candidate }),
    }),
  discoverRecommendations: (params?: {
    project_id?: string | null;
    language?: LanguageCode;
    limit?: number;
    force_refresh?: boolean;
  }) => {
    const qs = new URLSearchParams();
    if (params?.project_id) qs.set('project_id', params.project_id);
    if (params?.language) qs.set('language', params.language);
    if (params?.limit != null) qs.set('limit', String(params.limit));
    if (params?.force_refresh) qs.set('force_refresh', 'true');
    const q = qs.toString();
    return request<DiscoverRecommendationsResponse>(`/api/discover/recommendations${q ? `?${q}` : ''}`);
  },

  // Settings, Providers, MCP
  getSettings: () => request<Record<string, any>>('/api/settings'),
  patchSettings: (patch: Record<string, any>) =>
    request<Record<string, any>>('/api/settings', { method: 'PATCH', body: JSON.stringify(patch) }),
  detectProviders: () => request<Record<string, any>>('/api/providers/detect'),
  /** `refresh` asks the providers again instead of using the sidecar's cached list. */
  listProviderModels: (refresh = false) =>
    request<ProviderModelsCatalog>(`/api/providers/models?refresh=${refresh}`),
  getMcpInfo: () => request<McpInfo>('/api/mcp/info'),
  listMcpClients: () => request<{ clients: McpClientApp[] }>('/api/mcp/clients'),
  connectMcpClient: (id: string) => request<McpClientApp>(`/api/mcp/clients/${id}`, { method: 'PUT' }),
  disconnectMcpClient: (id: string) => request<McpClientApp>(`/api/mcp/clients/${id}`, { method: 'DELETE' }),
  downloadMcpBundle: async (): Promise<Blob> => {
    const resp = await reach('/api/mcp/bundle');
    if (!resp.ok) throw await toApiError(resp);
    return resp.blob();
  },
  getSearchIndex: () => request<SearchIndexStatus>('/api/search/index'),
  downloadSearchModel: (model: string) =>
    request<SearchIndexStatus>('/api/search/model/download', { method: 'POST', body: JSON.stringify({ model }) }),

  // Retractions, corrections and new versions
  listAlerts: () => request<PaperAlert[]>('/api/alerts'),
  checkAlerts: (body: { project_id?: string; paper_id?: string }) =>
    request<{ checked: number; created: number; alerts: PaperAlert[] }>('/api/alerts/check', {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  dismissAlert: (alertId: string) =>
    request<{ dismissed: boolean }>(`/api/alerts/${alertId}/dismiss`, { method: 'POST' }),

  /** What is on screen, so that an agent can be asked about "this paragraph". An empty body clears it. */
  reportReading: (body: {
    paper_id?: string;
    project_id?: string;
    page?: number;
    section_key?: string;
    selected_text?: string;
    view?: string;
  }) => request<void>('/api/reading-context', { method: 'POST', body: JSON.stringify(body) }),

  // Review log
  getReview: (projectId: string) => request<ReviewLog>(`/api/projects/${projectId}/review`),
  recordReviewSearch: (
    projectId: string,
    body: {
      query: string;
      params: Record<string, unknown>;
      source_status: Record<string, DiscoverSourceStatus>;
      candidates: DiscoverCandidate[];
    }
  ) =>
    request<ReviewSearch>(`/api/projects/${projectId}/review/searches`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
  repeatReviewSearch: (projectId: string, searchId: string) =>
    request<ReviewSearch>(`/api/projects/${projectId}/review/searches/${searchId}/repeat`, { method: 'POST' }),
  putReviewDecision: (
    projectId: string,
    body: Pick<ReviewDecision, 'title' | 'identifier' | 'year' | 'decision' | 'reason' | 'stage'>
  ) => request<unknown>(`/api/projects/${projectId}/review/decisions`, { method: 'PUT', body: JSON.stringify(body) }),
  deleteReviewDecision: (projectId: string, key: string) =>
    request<{ deleted: boolean }>(`/api/projects/${projectId}/review/decisions?key=${encodeURIComponent(key)}`, {
      method: 'DELETE',
    }),
  exportReview: (projectId: string, format: 'markdown' | 'csv') =>
    request<string>(`/api/projects/${projectId}/review/export?format=${format}`),

  // Extraction tables
  listTables: (projectId: string) => request<ExtractionTableSummary[]>(`/api/projects/${projectId}/tables`),
  createTable: (
    projectId: string,
    body: { title?: string; columns?: Array<{ label: string; question?: string }>; paper_ids?: string[]; language: string }
  ) => request<ExtractionTable>(`/api/projects/${projectId}/tables`, { method: 'POST', body: JSON.stringify(body) }),
  getTable: (tableId: string) => request<ExtractionTable>(`/api/tables/${tableId}`),
  updateTable: (
    tableId: string,
    body: {
      title?: string;
      add_columns?: Array<{ label: string; question?: string }>;
      remove_column?: string;
      paper_ids?: string[];
    }
  ) => request<ExtractionTable>(`/api/tables/${tableId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteTable: (tableId: string) => request<{ deleted: boolean }>(`/api/tables/${tableId}`, { method: 'DELETE' }),
  putTableCells: (
    tableId: string,
    cells: Array<{ paper_id: string; column: string; value: string; quote?: string }>
  ) =>
    request<{ saved: number; rejected: Array<{ paper_id: string; column?: string; why: string; reason?: string }> }>(
      `/api/tables/${tableId}/cells`,
      { method: 'PUT', body: JSON.stringify({ cells }) }
    ),
  autofillTable: (tableId: string, body: { paper_id?: string; language: string }) =>
    request<{
      saved: number;
      rejected: Array<{ paper_id: string; column?: string; why: string; reason?: string }>;
      failed_papers: number;
      table: ExtractionTable;
    }>(`/api/tables/${tableId}/autofill`, { method: 'POST', body: JSON.stringify(body) }),
  exportTable: (tableId: string, format: 'markdown' | 'csv') =>
    request<string>(`/api/tables/${tableId}/export?format=${format}`),

  // Token usage
  getUsage: (params?: { paper_id?: string; days?: number; hours?: number }) => {
    const qs = new URLSearchParams();
    if (params?.paper_id) qs.set('paper_id', params.paper_id);
    if (params?.days != null) qs.set('days', String(params.days));
    if (params?.hours != null) qs.set('hours', String(params.hours));
    const q = qs.toString();
    return request<UsageSummary>(`/api/usage${q ? `?${q}` : ''}`);
  },
  clearUsage: () => request<{ cleared: number }>('/api/usage', { method: 'DELETE' }),

  // Agent infrastructure: tokens, audit, reviews, headless runs, watchers, algorithm spec
  listAgentTokens: () => request<AgentToken[]>('/api/agent/tokens'),
  createAgentToken: (body: { name: string; scopes: AgentScope[]; daily_budget_usd: number }) =>
    request<AgentTokenCreated>('/api/agent/tokens', { method: 'POST', body: JSON.stringify(body) }),
  revokeAgentToken: (tokenId: string) =>
    request<{ revoked: boolean }>(`/api/agent/tokens/${tokenId}`, { method: 'DELETE' }),

  listAgentAudit: (limit = 100) => request<AgentAuditEntry[]>(`/api/agent/audit?limit=${limit}`),
  listPendingAgentReviews: () =>
    request<{ count: number; items: PendingReviewItem[] }>('/api/agent/pending-reviews'),
  reviewAgentContribution: (
    targetType: 'living_block' | 'studio_artifact',
    targetId: string,
    decision: 'accept' | 'reject'
  ) =>
    request<Record<string, any>>(`/api/agent/reviews/${targetType}/${targetId}`, {
      method: 'POST',
      body: JSON.stringify({ decision }),
    }),

  listAgentRuns: (status?: string) =>
    request<AgentRun[]>(`/api/agent/runs${status ? `?status=${encodeURIComponent(status)}` : ''}`),
  createAgentRun: (body: {
    kind: AgentRunKind;
    goal: string;
    project_id?: string;
    paper_id?: string;
    requires_approval?: boolean;
    budget_usd_limit?: number;
    params?: Record<string, any>;
  }) => request<AgentRun>('/api/agent/runs', { method: 'POST', body: JSON.stringify(body) }),
  getAgentRun: (runId: string) => request<AgentRun>(`/api/agent/runs/${runId}`),
  approveAgentRun: (runId: string) => request<AgentRun>(`/api/agent/runs/${runId}/approve`, { method: 'POST' }),
  cancelAgentRun: (runId: string) => request<AgentRun>(`/api/agent/runs/${runId}/cancel`, { method: 'POST' }),
  subscribeAgentRunEvents: (runId: string, onEvent: (ev: AgentEvent) => void): (() => void) => {
    const source = new EventSource(`${API_BASE}/api/agent/runs/${runId}/events`);
    const handle = (e: MessageEvent) => {
      try {
        onEvent(JSON.parse(e.data) as AgentEvent);
      } catch {
        // Ignore malformed events
      }
    };
    const types = [
      'queued',
      'started',
      'step',
      'warning',
      'paused_for_approval',
      'approved',
      'completed',
      'failed',
      'cancelled',
      'budget_exceeded',
    ];
    types.forEach((ev) => source.addEventListener(ev, handle as EventListener));
    source.onerror = () => source.close();
    return () => source.close();
  },

  listWatchers: (projectId?: string | null) =>
    request<LiteratureWatcher[]>(
      `/api/agent/watchers${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ''}`
    ),
  createWatcher: (body: {
    project_id: string;
    name: string;
    query: string;
    sources?: string[];
    seed_paper_id?: string;
    interval_hours?: number;
    enabled?: boolean;
    auto_import?: boolean;
  }) => request<LiteratureWatcher>('/api/agent/watchers', { method: 'POST', body: JSON.stringify(body) }),
  updateWatcher: (watcherId: string, body: Partial<LiteratureWatcher>) =>
    request<LiteratureWatcher>(`/api/agent/watchers/${watcherId}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteWatcher: (watcherId: string) =>
    request<{ deleted: boolean }>(`/api/agent/watchers/${watcherId}`, { method: 'DELETE' }),
  triggerWatcher: (watcherId: string) =>
    request<AgentRun>(`/api/agent/watchers/${watcherId}/run`, { method: 'POST' }),

  extractAlgorithmSpec: (paperId: string, body: { focus?: string; save_artifact?: boolean; language?: string } = {}) =>
    request<AlgorithmSpecData>(`/api/papers/${paperId}/algorithm-spec`, {
      method: 'POST',
      body: JSON.stringify(body),
    }),
};
