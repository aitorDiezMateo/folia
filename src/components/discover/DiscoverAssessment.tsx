import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Bell, BookOpen, Check, CircleAlert, CircleCheck, CircleSlash } from 'lucide-react';
import { api } from '../../services/api';
import type {
  DiscoverAssessment,
  DiscoverCoverage,
  DiscoverLocalMatch,
  DiscoverSource,
} from '../../types/folia';
import { Button } from '../common/ui';

const COVERAGE_STYLE: Record<DiscoverCoverage, { icon: React.ReactNode; tone: string; key: string }> = {
  high: { icon: <CircleCheck className="size-4" />, tone: 'text-ok', key: 'discover.coverageHigh' },
  partial: { icon: <CircleAlert className="size-4" />, tone: 'text-warn', key: 'discover.coveragePartial' },
  none: { icon: <CircleSlash className="size-4" />, tone: 'text-ink-2', key: 'discover.coverageNone' },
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
      className="fade-up mt-5 rounded-lg bg-rail px-4 py-3.5"
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
          <h2 className={`inline-flex items-center gap-1.5 text-[13px] font-semibold ${style.tone}`}>
            {style.icon}
            {t(style.key)}
          </h2>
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
          <Button
            size="sm"
            busy={watching}
            disabled={isWatched}
            icon={isWatched ? <Check className="size-3.5 text-ok" /> : <Bell className="size-3.5" />}
            onClick={() => void handleWatch()}
          >
            {isWatched ? t('discover.watchingTopic') : t('discover.watchTopic')}
          </Button>
        )}
      </div>

      <p className="mt-2 max-w-[78ch] text-sm leading-relaxed text-ink">
        {assessment.summary}
      </p>

      {assessment.gap_note && (
        <p className="mt-1.5 max-w-[78ch] text-[13px] leading-relaxed text-ink-2">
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
              className="inline-flex min-h-[26px] items-center rounded-md border border-line-strong bg-elevated px-2 py-1 text-left text-ink-2 transition-colors hover:border-line-control hover:text-ink"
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
      className="fade-up mt-5 border-b border-line pb-3.5"
    >
      <h2 className="flex items-center gap-1.5 text-[13px] font-semibold">
        <BookOpen className="size-3.5 text-ink-3" />
        {t('discover.localMatchesTitle', { count: matches.length })}
      </h2>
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
                      .join(', ')}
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
              size="sm"
              className="min-h-[26px]"
              aria-label={`${t('discover.open')}: ${match.title}`}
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
