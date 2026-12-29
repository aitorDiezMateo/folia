import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Bell, BookOpen, Check, Loader2 } from 'lucide-react';
import { api } from '../../services/api';
import type {
  DiscoverAssessment,
  DiscoverCoverage,
  DiscoverLocalMatch,
  DiscoverSource,
} from '../../types/folia';
import { Button } from '../common/ui';

const COVERAGE_STYLE: Record<DiscoverCoverage, { border: string; pill: string; key: string }> = {
  high: {
    border: 'border-ok/70',
    pill: 'bg-ok/12 text-ok',
    key: 'discover.coverageHigh',
  },
  partial: {
    border: 'border-warn/70',
    pill: 'bg-warn/12 text-warn',
    key: 'discover.coveragePartial',
  },
  none: {
    border: 'border-ink-3/60',
    pill: 'bg-hover text-ink-2',
    key: 'discover.coverageNone',
  },
};

interface DiscoverAssessmentPanelProps {
  query: string;
  assessment: DiscoverAssessment;
  projectId: string;
  sources: DiscoverSource[];
  onFollowUpQuery: (query: string) => void;
  onNotify: (message: string, tone?: 'info' | 'success' | 'error') => void;
}

export const DiscoverAssessmentPanel: React.FC<DiscoverAssessmentPanelProps> = ({
  query,
  assessment,
  projectId,
  sources,
  onFollowUpQuery,
  onNotify,
}) => {
  const { t } = useTranslation();
  const [watching, setWatching] = useState(false);
  const [watchedQuery, setWatchedQuery] = useState('');

  const style = COVERAGE_STYLE[assessment.coverage] || COVERAGE_STYLE.partial;
  const isWatched = watchedQuery === query;

  const handleWatch = async () => {
    if (!projectId || watching || isWatched) return;
    setWatching(true);
    try {
      await api.createWatcher({
        project_id: projectId,
        name: query.slice(0, 80),
        query,
        sources,
        interval_hours: 24,
        enabled: true,
        auto_import: false,
      });
      setWatchedQuery(query);
      onNotify(t('discover.watcherCreated'), 'success');
    } catch (err) {
      const msg = err instanceof Error && err.message ? err.message : t('discover.watcherFailed');
      onNotify(msg, 'error');
    } finally {
      setWatching(false);
    }
  };

  return (
    <section
      aria-label={t('discover.assessmentTitle')}
      className={`fade-up mt-4 border-l-2 py-0.5 pl-4 ${style.border}`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <span className={`inline-flex items-center rounded-full px-2 py-0.5 font-medium ${style.pill}`}>
            {t(style.key)}
          </span>
          {(assessment.direct_count > 0 || assessment.adjacent_count > 0) && (
            <span className="tabular-nums text-ink-3">
              {t('discover.coverageCounts', {
                direct: assessment.direct_count,
                adjacent: assessment.adjacent_count,
              })}
            </span>
          )}
        </div>
        {projectId && (
          <button
            type="button"
            disabled={watching || isWatched}
            onClick={() => void handleWatch()}
            className="inline-flex h-6 items-center gap-1 rounded px-1.5 text-xs font-medium text-ink-2 transition-colors hover:bg-hover hover:text-ink disabled:opacity-70"
          >
            {watching ? (
              <Loader2 className="size-3 animate-spin" />
            ) : isWatched ? (
              <Check className="size-3 text-ok" />
            ) : (
              <Bell className="size-3" />
            )}
            <span>{isWatched ? t('discover.watchingTopic') : t('discover.watchTopic')}</span>
          </button>
        )}
      </div>

      <p className="mt-2 max-w-[78ch] text-[13.5px] leading-relaxed text-ink">
        {assessment.summary}
      </p>

      {assessment.gap_note && (
        <p className="mt-1.5 max-w-[78ch] text-[12.5px] leading-relaxed text-ink-3">
          {assessment.gap_note}
        </p>
      )}

      {assessment.follow_up_queries.length > 0 && (
        <div className="mt-2.5 flex flex-wrap items-center gap-1.5 text-xs">
          <span className="mr-0.5 text-ink-3">{t('discover.followUpQueries')}:</span>
          {assessment.follow_up_queries.map((fq) => (
            <button
              key={fq}
              type="button"
              onClick={() => onFollowUpQuery(fq)}
              className="inline-flex min-h-[26px] items-center rounded-full bg-hover px-2.5 py-1 text-ink-2 transition-colors hover:bg-active hover:text-ink"
            >
              {fq}
            </button>
          ))}
        </div>
      )}
    </section>
  );
};

interface LocalMatchesStripProps {
  matches: DiscoverLocalMatch[];
  onOpenPaper: (paperId: string, pageNumber: number) => void;
}

export const LocalMatchesStrip: React.FC<LocalMatchesStripProps> = ({ matches, onOpenPaper }) => {
  const { t } = useTranslation();
  if (!matches.length) return null;

  return (
    <section
      aria-label={t('discover.localMatchesTitle', { count: matches.length })}
      className="fade-up mt-4 border-b border-line pb-3.5"
    >
      <div className="flex items-center gap-1.5 text-xs font-medium text-ok">
        <BookOpen className="size-3.5" />
        <span>{t('discover.localMatchesTitle', { count: matches.length })}</span>
      </div>
      <div className="mt-2 divide-y divide-line">
        {matches.map((match) => (
          <div
            key={match.paper_id}
            className="flex items-start justify-between gap-4 py-2 first:pt-1 last:pb-0"
          >
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-baseline gap-x-2 text-[13px]">
                <span className="font-medium text-ink">{match.title}</span>
                {match.year && <span className="text-xs tabular-nums text-ink-3">{match.year}</span>}
                {(match.project_name || match.page_number > 0) && (
                  <span className="text-xs text-ink-3">
                    {[match.project_name, match.page_number > 0 ? t('reader.pageN', { page: match.page_number }) : '']
                      .filter(Boolean)
                      .join(' · ')}
                  </span>
                )}
              </div>
              {match.snippet && (
                <p className="mt-0.5 line-clamp-1 max-w-[76ch] text-xs text-ink-2">
                  {match.snippet}
                </p>
              )}
            </div>
            <Button
              variant="link"
              className="min-h-[26px] shrink-0 px-1 py-0 text-xs"
              onClick={() => onOpenPaper(match.paper_id, match.page_number || 1)}
            >
              {t('discover.open')}
            </Button>
          </div>
        ))}
      </div>
    </section>
  );
};
