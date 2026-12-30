import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowUpRight, RefreshCw } from 'lucide-react';
import { api } from '../../services/api';
import type {
  DiscoverCandidate,
  DiscoverGraphRelation,
  DiscoverRecommendationsResponse,
  LanguageCode,
} from '../../types/folia';
import { Button, EmptyState, ErrorNotice, IconButton, SkeletonPapers } from '../common/ui';
import { DiscoverResultRow } from './DiscoverResultRow';

interface ProjectRecommendationsProps {
  projectId: string;
  projectName: string;
  aiLanguage: LanguageCode;
  exampleQueries: string[];
  importingIds: ReadonlySet<string>;
  resolveLibraryMatch: (candidate: DiscoverCandidate) => { inLibrary: boolean; paperId: string | null };
  onRunQuery: (query: string) => void;
  onImport: (candidate: DiscoverCandidate) => void;
  onOpenPaper: (paperId: string) => void;
  onExploreGraph: (candidate: DiscoverCandidate, relation: DiscoverGraphRelation) => void;
}

/** Searches to start from. Each one runs as it is. */
const QueryList: React.FC<{ queries: string[]; onRun: (query: string) => void }> = ({ queries, onRun }) => (
  <ul className="grid gap-x-8 sm:grid-cols-2">
    {queries.map((q) => (
      <li key={q} className="border-b border-line">
        <button
          type="button"
          onClick={() => onRun(q)}
          className="group flex min-h-11 w-full items-center justify-between gap-3 py-2 text-left text-sm leading-snug text-ink-2 transition-colors hover:text-accent"
        >
          {q}
          <ArrowUpRight className="size-4 shrink-0 text-ink-3 transition-colors group-hover:text-accent" />
        </button>
      </li>
    ))}
  </ul>
);

export const ProjectRecommendations: React.FC<ProjectRecommendationsProps> = ({
  projectId,
  projectName,
  aiLanguage,
  exampleQueries,
  importingIds,
  resolveLibraryMatch,
  onRunQuery,
  onImport,
  onOpenPaper,
  onExploreGraph,
}) => {
  const { t } = useTranslation();
  const [status, setStatus] = useState<'loading' | 'ready' | 'error'>('loading');
  const [data, setData] = useState<DiscoverRecommendationsResponse | null>(null);
  const seqRef = useRef(0);

  const loadRecommendations = useCallback(
    async (forceRefresh = false) => {
      if (!projectId) {
        setData(null);
        setStatus('ready');
        return;
      }
      const seq = ++seqRef.current;
      setStatus('loading');
      try {
        const res = await api.discoverRecommendations({
          project_id: projectId,
          language: aiLanguage,
          limit: 10,
          force_refresh: forceRefresh,
        });
        if (seq !== seqRef.current) return;
        setData(res);
        setStatus('ready');
      } catch {
        if (seq !== seqRef.current) return;
        setStatus('error');
      }
    },
    [aiLanguage, projectId]
  );

  useEffect(() => {
    void loadRecommendations(false);
  }, [loadRecommendations]);

  if (status === 'loading') {
    return (
      <section aria-busy className="pt-7">
        <p role="status" className="text-sm text-ink-2">
          {projectName
            ? t('discover.recommendationsLoading', { project: projectName })
            : t('discover.loading')}
        </p>
        <SkeletonPapers className="mt-2" />
      </section>
    );
  }

  const isStarter =
    !data ||
    data.mode === 'starter' ||
    (data.candidates.length === 0 && data.suggested_queries.length === 0);

  if (status === 'error' || isStarter) {
    return (
      <section>
        {status === 'error' && (
          <ErrorNotice
            className="mt-6"
            title={t('discover.recommendationsFailed')}
            action={
              <Button variant="outline" size="sm" onClick={() => void loadRecommendations(true)}>
                {t('discover.retry')}
              </Button>
            }
          />
        )}
        <EmptyState title={t('discover.emptyTitle')} className="pb-5 pt-8">
          {t('discover.emptyHint')}
        </EmptyState>
        {Array.isArray(exampleQueries) && <QueryList queries={exampleQueries} onRun={onRunQuery} />}
      </section>
    );
  }

  const basis =
    data.mode === 'library_seeds' && data.seed_count > 0
      ? t('discover.basedOnPapers', { count: data.seed_count })
      : data.mode === 'project_profile'
        ? t('discover.basedOnDescription')
        : '';

  return (
    <section className="pt-7">
      <div className="flex items-start justify-between gap-4">
        <div className="min-w-0">
          <h2 className="text-[17px] font-semibold tracking-[-0.01em]">
            {t('discover.recommendedFor', { project: data.project_name || projectName })}
          </h2>
          {data.theme_summary && (
            <p className="mt-1 max-w-[72ch] text-sm leading-relaxed text-ink-2">{data.theme_summary}</p>
          )}
          {basis && <p className="mt-1 text-xs text-ink-3">{basis}</p>}
        </div>
        <IconButton label={t('discover.refreshRecommendations')} onClick={() => void loadRecommendations(true)}>
          <RefreshCw className="size-3.5" />
        </IconButton>
      </div>

      {data.suggested_queries.length > 0 && (
        <div className="mt-4">
          <h3 className="text-xs font-medium text-ink-3">{t('discover.suggestedSearches')}</h3>
          <QueryList queries={data.suggested_queries} onRun={onRunQuery} />
        </div>
      )}

      {data.candidates.length > 0 ? (
        <div className="mt-4">
          {data.candidates.map((candidate) => {
            const { inLibrary, paperId } = resolveLibraryMatch(candidate);
            return (
              <DiscoverResultRow
                key={candidate.candidate_id}
                candidate={candidate}
                inLibrary={inLibrary}
                matchedPaperId={paperId}
                importing={importingIds.has(candidate.candidate_id)}
                onImport={onImport}
                onOpenPaper={onOpenPaper}
                onExploreGraph={onExploreGraph}
              />
            );
          })}
        </div>
      ) : (
        <p className="mt-6 text-sm text-ink-2">{t('discover.noRecommendations')}</p>
      )}
    </section>
  );
};
