import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Compass, RefreshCw, Sparkles } from 'lucide-react';
import { api } from '../../services/api';
import type {
  DiscoverCandidate,
  DiscoverGraphRelation,
  DiscoverRecommendationsResponse,
  LanguageCode,
} from '../../types/folia';
import { Button, IconButton, SkeletonLines } from '../common/ui';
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
      <section className="py-10">
        <p className="mb-6 text-sm text-ink-2">
          {projectName
            ? t('discover.recommendationsLoading', { project: projectName })
            : t('discover.loading')}
        </p>
        <div className="space-y-8">
          <SkeletonLines lines={3} />
          <SkeletonLines lines={3} />
          <SkeletonLines lines={2} />
        </div>
      </section>
    );
  }

  const isStarter =
    !data ||
    data.mode === 'starter' ||
    (data.candidates.length === 0 && data.suggested_queries.length === 0);

  if (status === 'error' || isStarter) {
    return (
      <section className="py-14">
        <div className="mx-auto max-w-2xl text-center">
          <Compass className="mx-auto size-7 text-ink-3" strokeWidth={1.5} />
          <h2 className="mt-3 text-base font-semibold">{t('discover.emptyTitle')}</h2>
          <p className="mt-1.5 text-sm leading-relaxed text-ink-2">{t('discover.emptyHint')}</p>
          {status === 'error' && (
            <Button variant="link" className="mt-2 text-xs" onClick={() => void loadRecommendations(true)}>
              {t('discover.retry')}
            </Button>
          )}
        </div>
        <div className="mx-auto mt-6 grid max-w-2xl gap-2 sm:grid-cols-2">
          {Array.isArray(exampleQueries) &&
            exampleQueries.map((example) => (
              <button
                key={example}
                type="button"
                onClick={() => onRunQuery(example)}
                className="rounded-lg border border-line px-3.5 py-2.5 text-left text-[13px] leading-snug text-ink-2 transition-colors hover:border-line-strong hover:bg-hover hover:text-ink"
              >
                {example}
              </button>
            ))}
        </div>
      </section>
    );
  }

  return (
    <section className="py-8">
      <div className="flex items-start justify-between gap-4 border-b border-line pb-4">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <Sparkles className="size-4 shrink-0 text-accent" />
            <h2 className="text-[15px] font-semibold">
              {t('discover.recommendedFor', { project: data.project_name || projectName })}
            </h2>
            {data.mode === 'library_seeds' && data.seed_count > 0 && (
              <span className="text-xs text-ink-3">
                · {t('discover.basedOnPapers', { count: data.seed_count })}
              </span>
            )}
            {data.mode === 'project_profile' && (
              <span className="text-xs text-ink-3">· {t('discover.basedOnDescription')}</span>
            )}
            {data.cached && <span className="text-xs text-ink-3">· {t('discover.cached')}</span>}
          </div>
          {data.theme_summary && (
            <p className="mt-1 max-w-2xl text-[13px] leading-relaxed text-ink-2">
              {data.theme_summary}
            </p>
          )}
        </div>
        <IconButton
          label={t('discover.refreshRecommendations')}
          onClick={() => void loadRecommendations(true)}
        >
          <RefreshCw className="size-3.5" />
        </IconButton>
      </div>

      {data.suggested_queries.length > 0 && (
        <div className="mt-4 grid gap-2 sm:grid-cols-2">
          {data.suggested_queries.map((sq) => (
            <button
              key={sq}
              type="button"
              onClick={() => onRunQuery(sq)}
              className="rounded-lg border border-line px-3.5 py-2.5 text-left text-[13px] leading-snug text-ink-2 transition-colors hover:border-line-strong hover:bg-hover hover:text-ink"
            >
              {sq}
            </button>
          ))}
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
