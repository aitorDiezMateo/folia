import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  ArrowLeft,
  Check,
  ChevronRight,
  ClipboardList,
  RefreshCw,
  Search,
  Sparkles,
  X,
} from 'lucide-react';
import { api } from '../../services/api';
import { detectIdentifier } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type {
  DiscoverCandidate,
  DiscoverGraphRelation,
  DiscoverGraphRequest,
  DiscoverGraphResponse,
  DiscoverSearchResponse,
  DiscoverSort,
  DiscoverSource,
  LanguageCode,
  Paper,
} from '../../types/folia';
import { FIELD } from '../common/field';
import { MarkdownRenderer } from '../common/MarkdownRenderer';
import {
  Button,
  EmptyState,
  ErrorNotice,
  IconButton,
  Kbd,
  PageHeader,
  Segmented,
  SkeletonLines,
  SkeletonPapers,
  Spinner,
} from '../common/ui';
import { DiscoverAssessmentPanel, LocalMatchesStrip } from './DiscoverAssessment';
import { DiscoverResultRow } from './DiscoverResultRow';
import { ProjectRecommendations } from './ProjectRecommendations';

type YearPreset = 'any' | '1y' | '3y' | '5y' | 'custom';

interface GraphStep {
  key: string;
  relation: DiscoverGraphRelation;
  seedTitle: string;
  request: Omit<DiscoverGraphRequest, 'project_id' | 'force_refresh'>;
  response: DiscoverGraphResponse | null;
  status: 'loading' | 'ready' | 'error';
  error: string;
}

interface SynthesisState {
  key: string;
  open: boolean;
  loading: boolean;
  markdown: string;
  generatedBy: string;
  error: string;
}

const filterChip = (active: boolean) =>
  `inline-flex h-7 items-center gap-1 rounded-md px-2 font-medium transition-colors ${
    active ? 'bg-accent-soft text-accent' : 'text-ink-2 hover:bg-hover hover:text-ink'
  }`;

const ALL_SOURCES: DiscoverSource[] = ['openalex', 'semantic_scholar', 'arxiv'];

const SOURCE_CHIP_LABEL: Record<string, string> = {
  openalex: 'OpenAlex',
  semantic_scholar: 'S2',
  arxiv: 'arXiv',
};

const normalizeDoi = (value?: string): string =>
  (value || '')
    .trim()
    .replace(/^(?:https?:\/\/(?:dx\.)?doi\.org\/|doi:\s*)/i, '')
    .toLowerCase();

const normalizeArxiv = (value?: string): string =>
  (value || '')
    .trim()
    .replace(/^(?:https?:\/\/(?:www\.)?arxiv\.org\/(?:abs|pdf|html)\/|arxiv:\s*)/i, '')
    .replace(/\.pdf$/i, '')
    .replace(/v\d+$/i, '')
    .toLowerCase();

const normalizeTitle = (value?: string): string =>
  (value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^\p{L}\p{N}]+/gu, ' ')
    .trim();

function findMatchingPaper(candidate: DiscoverCandidate, papers: Paper[]): Paper | null {
  const doi = normalizeDoi(candidate.doi);
  if (doi) {
    const hit = papers.find((p) => normalizeDoi(p.doi) === doi);
    if (hit) return hit;
  }
  const arxiv = normalizeArxiv(candidate.arxiv_id);
  if (arxiv) {
    const hit = papers.find((p) => normalizeArxiv(p.arxiv_id) === arxiv);
    if (hit) return hit;
  }
  const title = normalizeTitle(candidate.title);
  if (title.length >= 10) {
    const hit = papers.find((p) => normalizeTitle(p.title) === title);
    if (hit) return hit;
  }
  return null;
}

export const DiscoverView: React.FC = () => {
  const { t } = useTranslation();
  const projects = useFoliaStore((s) => s.projects);
  const activeProjectId = useFoliaStore((s) => s.activeProjectId);
  const allPapersById = useFoliaStore((s) => s.allPapersById);
  const settings = useFoliaStore((s) => s.settings);
  const uiLanguage = useFoliaStore((s) => s.uiLanguage);
  const discoverSeed = useFoliaStore((s) => s.discoverSeed);
  const consumeDiscoverSeed = useFoliaStore((s) => s.consumeDiscoverSeed);
  const importDiscoverCandidate = useFoliaStore((s) => s.importDiscoverCandidate);
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const notify = useFoliaStore((s) => s.notify);
  const selectProject = useFoliaStore((s) => s.selectProject);
  const openLibraryTab = useFoliaStore((s) => s.openLibraryTab);
  const setSettingsOpen = useFoliaStore((s) => s.setSettingsOpen);

  const [targetProjectId, setTargetProjectId] = useState<string>(activeProjectId || '');
  const effectiveProjectId = projects.some((p) => p.id === targetProjectId)
    ? targetProjectId
    : activeProjectId || projects[0]?.id || '';

  const [query, setQuery] = useState('');
  const [mode, setMode] = useState<'ai' | 'keyword'>('ai');
  const [yearPreset, setYearPreset] = useState<YearPreset>('any');
  const [yearFromInput, setYearFromInput] = useState('');
  const [openAccessOnly, setOpenAccessOnly] = useState(false);
  const [sort, setSort] = useState<DiscoverSort>('relevance');
  const [sources, setSources] = useState<DiscoverSource[]>(ALL_SOURCES);

  const [searchStatus, setSearchStatus] = useState<'idle' | 'loading' | 'error'>('idle');
  const [searchError, setSearchError] = useState('');
  const [searchResponse, setSearchResponse] = useState<DiscoverSearchResponse | null>(null);
  const [searchedProjectId, setSearchedProjectId] = useState<string>('');
  const [lastSearchArgs, setLastSearchArgs] = useState<{
    query: string;
    mode: 'ai' | 'keyword';
    yearFrom: number | null;
    openAccessOnly: boolean;
    sort: DiscoverSort;
    sources: DiscoverSource[];
  } | null>(null);

  const [graphStack, setGraphStack] = useState<GraphStep[]>([]);
  const [importingIds, setImportingIds] = useState<ReadonlySet<string>>(new Set());
  const [synthesis, setSynthesis] = useState<SynthesisState | null>(null);
  /** The search that is already in a project's review log, so it is not saved twice. */
  const [logged, setLogged] = useState<{ response: DiscoverSearchResponse; projectId: string } | null>(null);
  const [logging, setLogging] = useState(false);

  const requestSeq = useRef(0);
  const aiLanguage: LanguageCode = String(settings.ai_language || uiLanguage).startsWith('es') ? 'es' : 'en';

  const targetProjectPapers = useMemo(
    () =>
      Object.values(allPapersById).filter((p) => !effectiveProjectId || p.project_id === effectiveProjectId),
    [allPapersById, effectiveProjectId]
  );

  const parseYearFrom = useCallback((raw: string): number | null => {
    const trimmed = raw.trim();
    if (!trimmed) return null;
    const n = Number(trimmed);
    const maxYear = new Date().getFullYear() + 1;
    if (!Number.isInteger(n) || n < 1900 || n > maxYear) return null;
    return n;
  }, []);

  const executeSearch = useCallback(
    async (opts?: {
      overrideQuery?: string;
      overrideMode?: 'ai' | 'keyword';
      forceRefresh?: boolean;
      useLastArgs?: boolean;
    }) => {
      const base = opts?.useLastArgs && lastSearchArgs ? lastSearchArgs : null;
      const rawQuery = (opts?.overrideQuery ?? base?.query ?? query).trim();
      if (!rawQuery) return;

      const identifier = detectIdentifier(rawQuery);
      const nextMode = opts?.overrideMode ?? (identifier ? 'keyword' : base?.mode ?? mode);
      const nextYearFrom = base ? base.yearFrom : parseYearFrom(yearFromInput);
      const nextOa = base ? base.openAccessOnly : openAccessOnly;
      const nextSort = base ? base.sort : sort;
      const nextSources = base ? base.sources : sources;

      const seq = ++requestSeq.current;
      setGraphStack([]);
      setSearchStatus('loading');
      setSearchError('');
      setLastSearchArgs({
        query: rawQuery,
        mode: nextMode,
        yearFrom: nextYearFrom,
        openAccessOnly: nextOa,
        sort: nextSort,
        sources: nextSources,
      });

      try {
        const res = await api.discoverSearch({
          query: rawQuery,
          mode: nextMode,
          project_id: effectiveProjectId || null,
          sources: nextSources,
          year_from: nextYearFrom,
          open_access_only: nextOa,
          sort: nextSort,
          rerank: nextMode === 'ai',
          language: aiLanguage,
          force_refresh: Boolean(opts?.forceRefresh),
        });
        if (seq !== requestSeq.current) return;
        setSearchResponse(res);
        setSearchedProjectId(effectiveProjectId);
        setSearchStatus('idle');
      } catch (err) {
        if (seq !== requestSeq.current) return;
        setSearchStatus('error');
        setSearchError(err instanceof Error && err.message ? err.message : t('discover.errorTitle'));
      }
    },
    [aiLanguage, effectiveProjectId, lastSearchArgs, mode, openAccessOnly, parseYearFrom, query, sort, sources, t, yearFromInput]
  );

  const runGraph = useCallback(
    async (args: {
      relation: DiscoverGraphRelation;
      seedTitle: string;
      request: Omit<DiscoverGraphRequest, 'project_id' | 'force_refresh'>;
      resetStack?: boolean;
      forceRefresh?: boolean;
      replaceTop?: boolean;
    }) => {
      const seq = ++requestSeq.current;
      setSearchStatus((s) => (s === 'loading' ? 'idle' : s));
      const stepKey = `${args.relation}|${args.request.library_paper_id || ''}|${args.request.paper_ref || ''}|${args.seedTitle}`;
      const loadingStep: GraphStep = {
        key: stepKey,
        relation: args.relation,
        seedTitle: args.seedTitle,
        request: args.request,
        response: null,
        status: 'loading',
        error: '',
      };

      setGraphStack((prev) => {
        if (args.resetStack) return [loadingStep];
        if (args.replaceTop && prev.length > 0) return [...prev.slice(0, -1), loadingStep];
        return [...prev, loadingStep];
      });

      try {
        const res = await api.discoverGraph({
          ...args.request,
          project_id: effectiveProjectId || null,
          force_refresh: Boolean(args.forceRefresh),
        });
        if (seq !== requestSeq.current) return;
        setSearchedProjectId(effectiveProjectId);
        setGraphStack((prev) =>
          prev.map((step, i) =>
            i === prev.length - 1 && step.key === stepKey
              ? { ...step, status: 'ready', response: res, seedTitle: res.seed?.title || step.seedTitle }
              : step
          )
        );
      } catch (err) {
        if (seq !== requestSeq.current) return;
        setGraphStack((prev) =>
          prev.map((step, i) =>
            i === prev.length - 1 && step.key === stepKey
              ? {
                  ...step,
                  status: 'error',
                  error: err instanceof Error && err.message ? err.message : t('app.requestFailed'),
                }
              : step
          )
        );
      }
    },
    [effectiveProjectId, t]
  );

  useEffect(() => {
    if (!discoverSeed) return;
    const seed = discoverSeed;
    consumeDiscoverSeed();
    if (seed.library_paper_id) {
      const seedProjectId = allPapersById[seed.library_paper_id]?.project_id;
      if (seedProjectId) setTargetProjectId(seedProjectId);
    }
    void runGraph({
      relation: seed.relation,
      seedTitle: seed.title,
      resetStack: true,
      request: {
        library_paper_id: seed.library_paper_id ?? null,
        paper_ref: seed.paper_ref || seed.doi || seed.arxiv_id || '',
        title: seed.title,
        relation: seed.relation,
        limit: 25,
      },
    });
  }, [discoverSeed, consumeDiscoverSeed, runGraph, allPapersById]);

  const currentGraph = graphStack.length > 0 ? graphStack[graphStack.length - 1] : null;
  const activeCandidates = useMemo(
    () => (currentGraph ? currentGraph.response?.candidates || [] : searchResponse?.candidates || []),
    [currentGraph, searchResponse]
  );

  const parsedYearFrom = parseYearFrom(yearFromInput);

  const displayedCandidates = useMemo(() => {
    let list = activeCandidates;
    if (openAccessOnly) {
      list = list.filter(
        (c) => c.pdf_status === 'direct' || c.pdf_status === 'unpaywall_possible' || c.open_access
      );
    }
    if (!currentGraph && parsedYearFrom !== null) {
      list = list.filter((c) => c.year !== null && c.year >= parsedYearFrom);
    }
    if (!currentGraph && sources.length < ALL_SOURCES.length) {
      list = list.filter((c) => c.sources.some((s) => sources.includes(s)));
    }
    if (sort === 'citations') {
      list = [...list].sort(
        (a, b) => (b.citation_count || 0) - (a.citation_count || 0) || (b.year ?? 0) - (a.year ?? 0)
      );
    } else if (sort === 'recent') {
      list = [...list].sort(
        (a, b) => (b.year ?? 0) - (a.year ?? 0) || (b.citation_count || 0) - (a.citation_count || 0)
      );
    }
    return list;
  }, [activeCandidates, currentGraph, openAccessOnly, parsedYearFrom, sort, sources]);

  const filtersChangedFromLastSearch = useMemo(() => {
    if (currentGraph || !lastSearchArgs || searchStatus === 'loading') return false;
    const prevSources = [...lastSearchArgs.sources].sort().join(',');
    const curSources = [...sources].sort().join(',');
    return (
      lastSearchArgs.yearFrom !== parsedYearFrom ||
      lastSearchArgs.openAccessOnly !== openAccessOnly ||
      lastSearchArgs.sort !== sort ||
      prevSources !== curSources
    );
  }, [currentGraph, lastSearchArgs, openAccessOnly, parsedYearFrom, searchStatus, sort, sources]);

  const resetFilters = () => {
    setYearPreset('any');
    setYearFromInput('');
    setOpenAccessOnly(false);
    setSort('relevance');
    setSources(ALL_SOURCES);
  };

  const viewKey = currentGraph
    ? `graph:${currentGraph.key}:${currentGraph.response?.candidates.length || 0}`
    : searchResponse
      ? `search:${searchResponse.query}:${searchResponse.mode}:${searchResponse.candidates.length}`
      : '';

  const currentSynthesis = synthesis && synthesis.key === viewKey ? synthesis : null;

  const handleSynthesize = async () => {
    if (!activeCandidates.length || !viewKey) return;
    if (currentSynthesis && currentSynthesis.markdown && !currentSynthesis.loading) {
      setSynthesis((prev) => (prev ? { ...prev, open: !prev.open } : prev));
      return;
    }
    const queryLabel = currentGraph
      ? `${relationLabel(currentGraph.relation)}: ${currentGraph.seedTitle}`
      : searchResponse?.query || query.trim();

    setSynthesis({
      key: viewKey,
      open: true,
      loading: true,
      markdown: '',
      generatedBy: '',
      error: '',
    });

    try {
      const res = await api.discoverSynthesize({
        query: queryLabel,
        candidates: activeCandidates,
        language: aiLanguage,
      });
      setSynthesis((prev) =>
        prev && prev.key === viewKey
          ? { ...prev, loading: false, markdown: res.markdown, generatedBy: res.generated_by }
          : prev
      );
    } catch (err) {
      const message = err instanceof Error && err.message ? err.message : t('discover.synthesisFailed');
      setSynthesis((prev) => (prev && prev.key === viewKey ? { ...prev, loading: false, error: message } : prev));
      notify(message, 'error');
    }
  };

  const isLogged = Boolean(
    logged && logged.response === searchResponse && logged.projectId === effectiveProjectId
  );

  const saveToReviewLog = async () => {
    if (!searchResponse || !lastSearchArgs || !effectiveProjectId) return;
    const response = searchResponse;
    setLogging(true);
    try {
      const saved = await api.recordReviewSearch(effectiveProjectId, {
        query: response.query,
        params: {
          mode: response.mode,
          // The words that were sent to each source, which is what a methods section has to report.
          queries: response.mode === 'ai' ? response.plan?.queries || [] : [],
          sources: lastSearchArgs.sources.length < ALL_SOURCES.length ? lastSearchArgs.sources : [],
          year_from: response.plan?.year_from ?? lastSearchArgs.yearFrom,
          year_to: response.plan?.year_to ?? null,
          open_access_only: lastSearchArgs.openAccessOnly,
          sort: lastSearchArgs.sort,
        },
        source_status: response.source_status,
        candidates: response.candidates.slice(0, 100),
      });
      setLogged({ response, projectId: effectiveProjectId });
      notify(t('review.savedToast', { count: saved.new_count }), 'success');
    } catch (err) {
      notify(err instanceof Error && err.message ? err.message : t('app.requestFailed'), 'error');
    } finally {
      setLogging(false);
    }
  };

  const openReviewLog = async () => {
    if (effectiveProjectId !== activeProjectId) await selectProject(effectiveProjectId);
    openLibraryTab('review');
  };

  const handleImport = async (candidate: DiscoverCandidate) => {
    setImportingIds((prev) => new Set([...prev, candidate.candidate_id]));
    try {
      await importDiscoverCandidate(candidate, effectiveProjectId || undefined);
    } finally {
      setImportingIds((prev) => {
        const next = new Set(prev);
        next.delete(candidate.candidate_id);
        return next;
      });
    }
  };

  const handleExploreFromCandidate = (candidate: DiscoverCandidate, relation: DiscoverGraphRelation) => {
    const ref = candidate.doi || candidate.arxiv_id || candidate.s2_paper_id || candidate.openalex_id || '';
    void runGraph({
      relation,
      seedTitle: candidate.title,
      request: {
        paper_ref: ref,
        library_paper_id: candidate.library_paper_id ?? null,
        title: candidate.title,
        relation,
        limit: 25,
      },
    });
  };

  const applyYearPreset = (preset: Exclude<YearPreset, 'custom'>) => {
    setYearPreset(preset);
    if (preset === 'any') {
      setYearFromInput('');
      return;
    }
    const years = preset === '1y' ? 1 : preset === '3y' ? 3 : 5;
    setYearFromInput(String(new Date().getFullYear() - years));
  };

  const toggleSource = (src: DiscoverSource) => {
    setSources((prev) => {
      if (prev.includes(src)) {
        if (prev.length === 1) return prev;
        return prev.filter((s) => s !== src);
      }
      return [...prev, src];
    });
  };

  const relationLabel = (rel: DiscoverGraphRelation) =>
    rel === 'citations'
      ? t('discover.citedBy')
      : rel === 'references'
        ? t('discover.references')
        : t('discover.related');

  const sourceStatusLabel = (status: string) => {
    if (status === 'rate_limited') return t('discover.rateLimited');
    if (status === 'timeout') return t('discover.timeout');
    if (status === 'error') return t('discover.error');
    if (status === 'skipped') return t('discover.skipped');
    return '';
  };

  const needsOpenAlexKey =
    searchResponse?.source_status.openalex?.status === 'rate_limited' &&
    !settings.academic_search?.openalex?.has_api_key;
  const effectiveProject = projects.find((p) => p.id === effectiveProjectId) || null;
  const exampleQueries = t('discover.exampleQueries', { returnObjects: true }) as string[];
  const isBusy = currentGraph ? currentGraph.status === 'loading' : searchStatus === 'loading';
  const hasAnyResults = Boolean(currentGraph || searchResponse || searchStatus !== 'idle');

  const sourceOptionLabel = (src: DiscoverSource) =>
    src === 'openalex'
      ? t('discover.sourceOpenAlex')
      : src === 'semantic_scholar'
        ? t('discover.sourceS2')
        : t('discover.sourceArxiv');

  const resolveLibraryMatch = (candidate: DiscoverCandidate): { inLibrary: boolean; paperId: string | null } => {
    const matched = findMatchingPaper(candidate, targetProjectPapers);
    if (matched) return { inLibrary: true, paperId: matched.id };
    if (effectiveProjectId === searchedProjectId && candidate.in_library) {
      const id = candidate.library_paper_id;
      if (id && allPapersById[id]) return { inLibrary: true, paperId: id };
      if (!id) return { inLibrary: true, paperId: null };
    }
    return { inLibrary: false, paperId: null };
  };

  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-5xl px-5 pb-24 pt-6 sm:px-8 md:pt-9 lg:px-12">
        <PageHeader
          title={t('discover.title')}
          actions={
            projects.length > 0 && (
              <label className="block text-xs font-medium text-ink-2">
                <span className="mb-1 block">{t('discover.destinationProject')}</span>
                <select
                  value={effectiveProjectId}
                  onChange={(e) => setTargetProjectId(e.target.value)}
                  className={`${FIELD} max-w-60`}
                >
                  {projects.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.name}
                    </option>
                  ))}
                </select>
              </label>
            )
          }
        >
          {t('discover.subtitle')}
        </PageHeader>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            void executeSearch();
          }}
          className="focus-ring mt-6 flex min-h-11 flex-wrap items-center gap-2.5 rounded-lg border border-line-control/70 bg-elevated py-1 pl-3.5 pr-1.5 transition-[border-color,box-shadow]"
        >
          {searchStatus === 'loading' ? (
            <Spinner className="shrink-0" />
          ) : (
            <Search className="size-4 shrink-0 text-ink-3" />
          )}
          <input
            data-view-search
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Escape' && setQuery('')}
            placeholder={t('discover.placeholder')}
            aria-label={t('discover.placeholder')}
            className="h-8 min-w-48 flex-1 truncate bg-transparent text-sm"
          />
          {!query && <Kbd className="hidden sm:inline-flex">/</Kbd>}
          {query && (
            <IconButton label={t('discover.clear')} onClick={() => setQuery('')}>
              <X className="size-3.5" />
            </IconButton>
          )}
          <Segmented<'ai' | 'keyword'>
            label={t('discover.searchMode')}
            value={mode}
            onChange={setMode}
            options={[
              { id: 'ai', label: t('discover.aiSearch') },
              { id: 'keyword', label: t('discover.keywordSearch') },
            ]}
          />
          <Button type="submit" variant="primary" disabled={!query.trim() || searchStatus === 'loading'}>
            {t('discover.search')}
          </Button>
        </form>

        {/* Filter strip */}
        <div className="mt-3 flex flex-wrap items-center gap-x-4 gap-y-2 border-b border-line pb-3 text-xs text-ink-2">
          <div role="group" aria-label={t('discover.yearFrom')} className="inline-flex items-center gap-0.5">
            {(['any', '1y', '3y', '5y'] as const).map((preset) => (
              <button
                key={preset}
                type="button"
                aria-pressed={yearPreset === preset}
                onClick={() => applyYearPreset(preset)}
                className={filterChip(yearPreset === preset)}
              >
                {preset === 'any'
                  ? t('discover.yearAny')
                  : preset === '1y'
                    ? t('discover.year1y')
                    : preset === '3y'
                      ? t('discover.year3y')
                      : t('discover.year5y')}
              </button>
            ))}
            <input
              type="number"
              min={1900}
              max={new Date().getFullYear() + 1}
              value={yearFromInput}
              onChange={(e) => {
                setYearFromInput(e.target.value);
                setYearPreset(e.target.value.trim() ? 'custom' : 'any');
              }}
              onKeyDown={(e) => {
                if (e.key === 'Enter') {
                  e.preventDefault();
                  void executeSearch();
                }
              }}
              placeholder={t('discover.yearFrom')}
              aria-label={t('discover.yearFrom')}
              className="focus-ring ml-1 h-7 w-20 rounded-md border border-line-control/70 bg-elevated px-2 text-xs tabular-nums text-ink transition-[border-color,box-shadow]"
            />
          </div>

          <button
            type="button"
            aria-pressed={openAccessOnly}
            onClick={() => setOpenAccessOnly((v) => !v)}
            className={filterChip(openAccessOnly)}
          >
            {openAccessOnly && <Check className="size-3.5" />}
            {t('discover.pdfOnly')}
          </button>

          <label className="inline-flex items-center gap-1.5 text-ink-3">
            <span>{t('discover.sort')}</span>
            <select
              value={sort}
              onChange={(e) => setSort(e.target.value as DiscoverSort)}
              className="h-7 rounded-md bg-transparent pl-1.5 text-xs font-medium text-ink hover:bg-hover"
            >
              <option value="relevance">{t('discover.sortRelevance')}</option>
              <option value="citations">{t('discover.sortCitations')}</option>
              <option value="recent">{t('discover.sortRecent')}</option>
            </select>
          </label>

          <div role="group" aria-label={t('discover.sources')} className="inline-flex flex-wrap items-center gap-0.5">
            {ALL_SOURCES.map((src) => {
              const active = sources.includes(src);
              return (
                <button
                  key={src}
                  type="button"
                  aria-pressed={active}
                  onClick={() => toggleSource(src)}
                  className={filterChip(active)}
                >
                  {active && <Check className="size-3.5" />}
                  {sourceOptionLabel(src)}
                </button>
              );
            })}
          </div>

          {filtersChangedFromLastSearch && (
            <Button variant="outline" size="sm" className="fade-in ml-auto" onClick={() => void executeSearch()}>
              {t('discover.applyFilters')}
            </Button>
          )}
        </div>

        {/* Snowballing breadcrumb */}
        {graphStack.length > 0 && (
          <nav
            aria-label={t('discover.trail')}
            className="mt-4 flex flex-wrap items-center justify-between gap-3 border-b border-line pb-3 text-xs"
          >
            <div className="flex min-w-0 flex-wrap items-center gap-1 text-ink-2">
              <button
                type="button"
                onClick={() => {
                  requestSeq.current += 1;
                  setGraphStack([]);
                }}
                className="inline-flex min-h-[26px] shrink-0 items-center font-medium text-accent hover:underline underline-offset-3"
              >
                {searchResponse ? t('discover.searchResults') : t('discover.title')}
              </button>
              {graphStack.map((step, idx) => {
                const isLast = idx === graphStack.length - 1;
                const label = `${relationLabel(step.relation)}: “${step.seedTitle}”`;
                return (
                  <React.Fragment key={`${step.key}-${idx}`}>
                    <ChevronRight className="size-3.5 shrink-0 text-ink-3" />
                    {isLast ? (
                      <span aria-current="page" className="max-w-xs truncate font-medium text-ink" data-tip={label}>
                        {label}
                      </span>
                    ) : (
                      <button
                        type="button"
                        data-tip={label}
                        onClick={() => {
                          requestSeq.current += 1;
                          setGraphStack((prev) => prev.slice(0, idx + 1));
                        }}
                        className="inline-flex min-h-[26px] max-w-52 items-center truncate text-ink-2 hover:text-ink hover:underline underline-offset-3"
                      >
                        {label}
                      </button>
                    )}
                  </React.Fragment>
                );
              })}
            </div>
            <Button
              variant="link"
              icon={<ArrowLeft className="size-3.5" />}
              className="min-h-[26px] text-xs"
              onClick={() => {
                requestSeq.current += 1;
                setGraphStack([]);
              }}
            >
              {t('discover.backToSearch')}
            </Button>
          </nav>
        )}

        {/* AI transparency & source status strip (search mode) */}
        {!currentGraph && searchResponse && searchStatus === 'idle' && (
          <section className="mt-4 space-y-2.5 border-b border-line pb-3.5">
            {searchResponse.plan && (
              <div className="space-y-1.5">
                {(searchResponse.plan.intent_summary || searchResponse.plan.year_from) && (
                  <p className="text-[13px] leading-relaxed text-ink-2">
                    {searchResponse.plan.intent_summary && (
                      <>
                        <span className="mr-1.5 font-medium text-ink">{t('discover.intentSummary')}:</span>
                        {searchResponse.plan.intent_summary}
                      </>
                    )}
                    {searchResponse.plan.year_from && (
                      <button
                        type="button"
                        onClick={() => {
                          setYearFromInput(String(searchResponse.plan?.year_from));
                          setYearPreset('custom');
                        }}
                        className="ml-2 font-medium text-accent hover:underline underline-offset-3"
                      >
                        {t('discover.sinceYear', { year: searchResponse.plan.year_from })}
                      </button>
                    )}
                  </p>
                )}
                {searchResponse.plan.queries.length > 0 && (
                  <div className="flex flex-wrap items-center gap-1.5 text-xs">
                    <span className="mr-0.5 text-ink-3">{t('discover.executedQueries')}:</span>
                    {searchResponse.plan.queries.map((q) => (
                      <button
                        key={q}
                        type="button"
                        onClick={() => {
                          setQuery(q);
                          setMode('keyword');
                          void executeSearch({ overrideQuery: q, overrideMode: 'keyword' });
                        }}
                        className="inline-flex min-h-[26px] items-center rounded-md bg-hover px-2 py-1 text-left text-ink-2 transition-colors hover:bg-active hover:text-ink"
                      >
                        {q}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-ink-3">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                {Object.entries(searchResponse.source_status).map(([src, info]) => {
                  const label = SOURCE_CHIP_LABEL[src] || src;
                  const problem = info.status !== 'ok' && info.status !== 'skipped';
                  const statusNote = sourceStatusLabel(info.status);
                  return (
                    <span
                      key={src}
                      data-tip={info.message || undefined}
                      className={`inline-flex items-center gap-1.5 tabular-nums ${problem ? 'text-warn' : ''}`}
                    >
                      <span>{label}</span>
                      <span className={problem ? '' : 'font-medium text-ink-2'}>{info.status === 'ok' ? info.count : statusNote}</span>
                    </span>
                  );
                })}
                {searchResponse.total_before_dedup > searchResponse.candidates.length && (
                  <span className="tabular-nums">
                    {t('discover.dedupMeta', {
                      count: searchResponse.candidates.length,
                      total: searchResponse.total_before_dedup,
                    })}
                  </span>
                )}
                {searchResponse.cached && <span>{t('discover.cached')}</span>}
              </div>
              <div className="flex items-center gap-1.5">
                {activeCandidates.length > 0 && effectiveProjectId && (
                  <Button
                    variant="link"
                    icon={isLogged ? <Check className="size-3.5" /> : <ClipboardList className="size-3.5" />}
                    busy={logging}
                    className="h-7 px-1.5 text-xs"
                    onClick={() => void (isLogged ? openReviewLog() : saveToReviewLog())}
                  >
                    {isLogged ? t('review.open') : t('review.save')}
                  </Button>
                )}
                {activeCandidates.length > 0 && (
                  <Button
                    variant="link"
                    icon={<Sparkles className="size-3.5" />}
                    busy={Boolean(currentSynthesis?.loading)}
                    className="h-7 px-1.5 text-xs"
                    onClick={() => void handleSynthesize()}
                  >
                    {currentSynthesis?.loading
                      ? t('discover.synthesizing')
                      : currentSynthesis?.open && currentSynthesis.markdown
                        ? t('discover.hideSynthesis')
                        : t('discover.synthesize')}
                  </Button>
                )}
                <IconButton
                  label={t('discover.refresh')}
                  onClick={() => void executeSearch({ forceRefresh: true, useLastArgs: true })}
                >
                  <RefreshCw className="size-3.5" />
                </IconButton>
              </div>
            </div>
            {needsOpenAlexKey && (
              <p className="flex flex-wrap items-baseline gap-x-2 text-[13px] leading-relaxed text-ink-2">
                {t('discover.openalexQuota')}
                <Button variant="link" size="sm" onClick={() => setSettingsOpen(true, 'academic')}>
                  {t('discover.addKey')}
                </Button>
              </p>
            )}
          </section>
        )}

        {/* Graph metadata strip */}
        {currentGraph && currentGraph.status === 'ready' && currentGraph.response && (
          <section className="mt-3 flex flex-wrap items-center justify-between gap-2 border-b border-line pb-3 text-xs text-ink-3">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
              <span className="tabular-nums">
                {t('discover.graphSource', {
                  source: SOURCE_CHIP_LABEL[currentGraph.response.source] || currentGraph.response.source,
                })}
              </span>
              {currentGraph.response.cached && <span>{t('discover.cached')}</span>}
              {currentGraph.response.warning && (
                <span className="text-warn">{currentGraph.response.warning}</span>
              )}
            </div>
            <div className="flex items-center gap-1.5">
              {activeCandidates.length > 0 && (
                <Button
                  variant="link"
                  icon={<Sparkles className="size-3.5" />}
                  busy={Boolean(currentSynthesis?.loading)}
                  className="h-7 px-1.5 text-xs"
                  onClick={() => void handleSynthesize()}
                >
                  {currentSynthesis?.loading
                    ? t('discover.synthesizing')
                    : currentSynthesis?.open && currentSynthesis.markdown
                      ? t('discover.hideSynthesis')
                      : t('discover.synthesize')}
                </Button>
              )}
              <IconButton
                label={t('discover.refresh')}
                onClick={() =>
                  void runGraph({
                    relation: currentGraph.relation,
                    seedTitle: currentGraph.seedTitle,
                    request: currentGraph.request,
                    replaceTop: true,
                    forceRefresh: true,
                  })
                }
              >
                <RefreshCw className="size-3.5" />
              </IconButton>
            </div>
          </section>
        )}

        {/* Collapsible synthesis editorial block */}
        {currentSynthesis?.open && (
          <section className="fade-up mt-5 rounded-lg bg-rail px-5 py-4">
            <div className="mb-2 flex items-center justify-between gap-3">
              <h2 className="text-sm font-semibold">{t('discover.synthesisTitle')}</h2>
              <IconButton
                label={t('app.close')}
                className="size-6"
                onClick={() => setSynthesis((prev) => (prev ? { ...prev, open: false } : prev))}
              >
                <X className="size-3.5" />
              </IconButton>
            </div>
            {currentSynthesis.loading ? (
              <SkeletonLines lines={4} className="py-1" />
            ) : currentSynthesis.error ? (
              <p className="text-sm text-bad">{currentSynthesis.error}</p>
            ) : (
              <div tabIndex={0} role="region" aria-label={t('discover.synthesisTitle')} className="max-h-[380px] overflow-y-auto pr-2">
                <MarkdownRenderer content={currentSynthesis.markdown} className="chat-prose" />
              </div>
            )}
          </section>
        )}

        {/* Simultaneous local library co-search & honest AI assessment */}
        {!currentGraph && searchResponse && searchStatus === 'idle' && (
          <>
            {(searchResponse.local_matches?.length || 0) > 0 && (
              <LocalMatchesStrip
                matches={searchResponse.local_matches || []}
                onOpenPaper={(paperId, pageNumber) => openPaperTab(paperId, pageNumber)}
              />
            )}
            {searchResponse.assessment && (
              <DiscoverAssessmentPanel
                query={searchResponse.query}
                assessment={searchResponse.assessment}
                projectId={effectiveProjectId}
                sources={sources}
                onFollowUpQuery={(fq) => {
                  setQuery(fq);
                  setMode('ai');
                  void executeSearch({ overrideQuery: fq, overrideMode: 'ai' });
                }}
                onNotify={notify}
              />
            )}
          </>
        )}

        {/* Content states */}
        {!hasAnyResults ? (
          <ProjectRecommendations
            projectId={effectiveProjectId}
            projectName={effectiveProject?.name || ''}
            aiLanguage={aiLanguage}
            exampleQueries={exampleQueries}
            importingIds={importingIds}
            resolveLibraryMatch={resolveLibraryMatch}
            onRunQuery={(q) => {
              setQuery(q);
              setMode('ai');
              void executeSearch({ overrideQuery: q, overrideMode: 'ai' });
            }}
            onImport={(c) => void handleImport(c)}
            onOpenPaper={(id) => openPaperTab(id)}
            onExploreGraph={handleExploreFromCandidate}
          />
        ) : isBusy ? (
          <section aria-busy className="pt-7">
            <p role="status" className="text-sm text-ink-2">
              {currentGraph
                ? t('discover.loadingGraph')
                : mode === 'ai'
                  ? t('discover.loadingAi')
                  : t('discover.loading')}
            </p>
            <SkeletonPapers rows={4} className="mt-2" />
          </section>
        ) : (currentGraph ? currentGraph.status === 'error' : searchStatus === 'error') ? (
          <ErrorNotice
            className="mt-6"
            title={t('discover.errorTitle')}
            message={currentGraph ? currentGraph.error : searchError}
            action={
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                if (currentGraph) {
                  void runGraph({
                    relation: currentGraph.relation,
                    seedTitle: currentGraph.seedTitle,
                    request: currentGraph.request,
                    replaceTop: true,
                    forceRefresh: true,
                  });
                } else {
                  void executeSearch({ useLastArgs: true });
                }
              }}
            >
              {t('discover.retry')}
            </Button>
            }
          />
        ) : activeCandidates.length === 0 ? (
          !currentGraph && searchResponse?.assessment ? null : (
            <EmptyState title={t('discover.noResults')}>{t('discover.noResultsHint')}</EmptyState>
          )
        ) : displayedCandidates.length === 0 ? (
          <EmptyState
            title={t('discover.filteredOut')}
            actions={
              <Button variant="outline" onClick={resetFilters}>
                {t('discover.resetFilters')}
              </Button>
            }
          />
        ) : (
          <section className="mt-1">
            {displayedCandidates.map((candidate) => {
              const { inLibrary, paperId } = resolveLibraryMatch(candidate);
              return (
                <DiscoverResultRow
                  key={candidate.candidate_id}
                  candidate={candidate}
                  inLibrary={inLibrary}
                  matchedPaperId={paperId}
                  importing={importingIds.has(candidate.candidate_id)}
                  onImport={(c) => void handleImport(c)}
                  onOpenPaper={(id) => openPaperTab(id)}
                  onExploreGraph={handleExploreFromCandidate}
                />
              );
            })}
          </section>
        )}
      </div>
    </main>
  );
};
