import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Compass, RefreshCw, Undo2 } from 'lucide-react';
import { api } from '../../services/api';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type {
  Project,
  ReviewDecisionKind,
  ReviewLog,
  ReviewSearch,
  ReviewStage,
  ReviewWork,
} from '../../types/folia';
import { FIELD } from '../common/field';
import { Button, ConfirmDelete, EmptyState, ErrorNotice, Segmented, SkeletonPapers } from '../common/ui';
import { When } from '../common/When';
import { ExportMenu } from './ExportMenu';

const STAGES: ReviewStage[] = ['title', 'abstract', 'full_text'];
const DECISIONS: ReviewDecisionKind[] = ['include', 'maybe', 'exclude'];
const PAGE = 20;

const SOURCE_NAMES: Record<string, string> = {
  openalex: 'OpenAlex',
  semantic_scholar: 'Semantic Scholar',
  arxiv: 'arXiv',
};
const SOURCE_PROBLEMS: Record<string, string> = {
  rate_limited: 'discover.rateLimited',
  timeout: 'discover.timeout',
  skipped: 'discover.skipped',
};

const workUrl = (identifier: string): string => {
  if (/^10\./.test(identifier)) return `https://doi.org/${identifier}`;
  const arxiv = identifier.match(/^arxiv:(.+)$/i);
  return arxiv ? `https://arxiv.org/abs/${arxiv[1]}` : '';
};

/** `agent:Claude Code` is written by an agent; anything a person did carries no name. */
const agentName = (createdBy: string): string => (createdBy === 'human' ? '' : createdBy.replace(/^agent:/, ''));

/** The title opens the paper when it is in the library, and its page on the web when it is not. */
const WorkTitle: React.FC<{ work: ReviewWork }> = ({ work }) => {
  const { t } = useTranslation();
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const url = workUrl(work.identifier);
  const { paper_id: paperId } = work;
  const look = 'text-left text-sm font-medium leading-snug hover:text-accent';
  return (
    <div className="min-w-0">
      {paperId ? (
        <button type="button" className={look} onClick={() => openPaperTab(paperId)}>
          {work.title}
        </button>
      ) : url ? (
        <a href={url} target="_blank" rel="noreferrer" className={look}>
          {work.title}
        </a>
      ) : (
        <span className="text-sm font-medium leading-snug">{work.title}</span>
      )}
      <p className="mt-0.5 flex flex-wrap gap-x-4 text-xs text-ink-3">
        {work.year && <span className="tabular-nums">{work.year}</span>}
        {work.identifier && <span className="break-all">{work.identifier}</span>}
        {paperId && <span className="text-ok">{t('discover.inLibrary')}</span>}
      </p>
    </div>
  );
};

const PendingRow: React.FC<{
  work: ReviewWork;
  onDecide: (decision: ReviewDecisionKind, reason: string) => Promise<void>;
}> = ({ work, onDecide }) => {
  const { t } = useTranslation();
  const [excluding, setExcluding] = useState(false);
  const [reason, setReason] = useState('');
  const [busy, setBusy] = useState(false);

  const decide = async (decision: ReviewDecisionKind, why = '') => {
    setBusy(true);
    await onDecide(decision, why);
    setBusy(false);
  };

  return (
    <li className="py-3">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2">
        <div className="min-w-0 flex-[1_1_20rem]">
          <WorkTitle work={work} />
        </div>
        <div role="group" aria-label={t('review.decide', { title: work.title })} className="flex shrink-0 gap-1">
          <Button data-decide size="sm" variant="outline" disabled={busy} onClick={() => void decide('include')}>
            {t('review.actions.include')}
          </Button>
          <Button size="sm" disabled={busy} onClick={() => void decide('maybe')}>
            {t('review.actions.maybe')}
          </Button>
          <Button size="sm" disabled={busy} aria-expanded={excluding} onClick={() => setExcluding(!excluding)}>
            {t('review.actions.exclude')}
          </Button>
        </div>
      </div>
      {excluding && (
        <form
          className="fade-up mt-2 flex max-w-xl items-center gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            if (reason.trim()) void decide('exclude', reason.trim());
          }}
        >
          <input
            autoFocus
            value={reason}
            maxLength={300}
            onChange={(e) => setReason(e.target.value)}
            onKeyDown={(e) => e.key === 'Escape' && setExcluding(false)}
            aria-label={t('review.reason')}
            placeholder={t('review.reasonPlaceholder')}
            className={FIELD}
          />
          <Button type="submit" variant="outline" busy={busy} disabled={!reason.trim()}>
            {t('review.actions.exclude')}
          </Button>
        </form>
      )}
    </li>
  );
};

const SearchRow: React.FC<{ search: ReviewSearch; repeating: boolean; onRepeat: () => void }> = ({
  search,
  repeating,
  onRepeat,
}) => {
  const { t } = useTranslation();
  const agent = agentName(search.created_by);
  const since = search.params.year_from;
  const sources = Object.entries(search.sources).map(([name, info]) => {
    const label = SOURCE_NAMES[name] || name;
    return info.status === 'ok'
      ? `${label} ${info.count}`
      : `${label}: ${t(SOURCE_PROBLEMS[info.status] || 'discover.error').toLowerCase()}`;
  });
  return (
    <li className="flex flex-wrap items-start justify-between gap-x-6 gap-y-2 py-3">
      <div className="min-w-0 flex-[1_1_20rem]">
        <p className="break-words text-sm font-medium leading-snug">{search.query}</p>
        <p className="mt-1 flex flex-wrap gap-x-4 gap-y-0.5 text-xs text-ink-2">
          <span className="tabular-nums">
            {t('review.searchResults', { count: search.result_count, fresh: search.new_count })}
          </span>
          {Boolean(since) && <span className="tabular-nums">{t('discover.sinceYear', { year: since })}</span>}
          <span className="tabular-nums text-ink-3">{sources.join(', ')}</span>
        </p>
        <p className="mt-0.5 flex flex-wrap gap-x-4 text-xs text-ink-3">
          <When value={search.created_at} />
          {search.repeats && <span>{t('review.repeated')}</span>}
          {agent && <span>{t('agents.addedBy', { actor: agent })}</span>}
        </p>
      </div>
      <Button size="sm" icon={<RefreshCw className="size-3.5" />} busy={repeating} onClick={onRepeat}>
        {t('review.repeat')}
      </Button>
    </li>
  );
};

/** How the papers of a project were found, and why each one is in or out. */
export const ReviewLogView: React.FC<{ project: Project }> = ({ project }) => {
  const { t, i18n } = useTranslation();
  const openDiscover = useFoliaStore((s) => s.openDiscover);
  const notify = useFoliaStore((s) => s.notify);
  const [log, setLog] = useState<ReviewLog | null>(null);
  const [failed, setFailed] = useState('');
  const [stage, setStage] = useState<ReviewStage>('abstract');
  const [shown, setShown] = useState(PAGE);
  const [filter, setFilter] = useState<ReviewDecisionKind>('include');
  const [repeating, setRepeating] = useState<string | null>(null);
  const pendingRef = useRef<HTMLUListElement>(null);

  const load = useCallback(async () => {
    setFailed('');
    try {
      setLog(await api.getReview(project.id));
    } catch (err: any) {
      setFailed(err?.message || ' ');
    }
  }, [project.id]);
  useEffect(() => {
    setLog(null);
    void load();
  }, [load]);

  const decide = async (work: ReviewWork, index: number, decision: ReviewDecisionKind, reason: string) => {
    try {
      await api.putReviewDecision(project.id, {
        title: work.title,
        identifier: work.identifier,
        year: work.year,
        decision,
        reason,
        stage,
      });
      setFilter(decision);
      await load();
      // The row is gone: the keyboard goes on with the one that took its place.
      requestAnimationFrame(() => {
        const next = pendingRef.current?.querySelectorAll<HTMLElement>('[data-decide]');
        next?.[Math.min(index, next.length - 1)]?.focus();
      });
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const undo = async (key: string) => {
    try {
      await api.deleteReviewDecision(project.id, key);
      await load();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const repeat = async (search: ReviewSearch) => {
    setRepeating(search.id);
    try {
      const res = await api.repeatReviewSearch(project.id, search.id);
      const silent = Object.entries(res.sources)
        .filter(([, info]) => !['ok', 'skipped'].includes(info.status))
        .map(([name]) => SOURCE_NAMES[name] || name);
      notify(
        [
          t('review.repeatFound', { count: res.new_count }),
          silent.length ? t('review.repeatIncomplete', { sources: silent.join(', ') }) : '',
        ]
          .filter(Boolean)
          .join(' '),
        silent.length ? 'info' : 'success'
      );
      await load();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    } finally {
      setRepeating(null);
    }
  };

  if (failed) {
    return (
      <ErrorNotice
        className="mt-6"
        title={t('review.failed')}
        message={failed.trim()}
        action={
          <Button size="sm" variant="outline" onClick={() => void load()}>
            {t('app.retry')}
          </Button>
        }
      />
    );
  }
  if (!log) return <SkeletonPapers className="mt-4" />;

  if (!log.searches.length && !log.decisions.length) {
    return (
      <EmptyState
        title={t('review.emptyTitle')}
        actions={
          <Button variant="outline" icon={<Compass className="size-3.5" />} onClick={() => openDiscover()}>
            {t('library.findInDiscover')}
          </Button>
        }
      >
        {t('review.emptyDesc')}
      </EmptyState>
    );
  }

  const { counts } = log;
  const decisions = log.decisions.filter((d) => d.decision === filter);
  const figures = ['searches', 'results', 'unique', 'include', 'exclude'] as const;

  return (
    <div className="mt-5">
      <div className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3 border-b border-line pb-4">
        <dl className="flex flex-wrap gap-x-8 gap-y-2">
          {figures.map((name) => (
            <div key={name} className="flex flex-col-reverse">
              <dt className="text-xs text-ink-2">{t(`review.figures.${name}`)}</dt>
              <dd className="text-[15px] font-semibold tabular-nums">{counts[name].toLocaleString(i18n.language)}</dd>
            </div>
          ))}
        </dl>
        <ExportMenu
          name={`${project.name} ${t('review.title')}`}
          load={(format) => api.exportReview(project.id, format)}
        />
      </div>

      {log.undecided.length > 0 && (
        <section className="mt-6">
          <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
            <h2 className="text-[15px] font-semibold">
              {t('review.pending')}{' '}
              <span className="font-normal tabular-nums text-ink-3">
                {counts.undecided.toLocaleString(i18n.language)}
              </span>
            </h2>
            <label className="flex items-center gap-1.5 text-[13px]">
              <span className="text-ink-3">{t('review.decidingBy')}</span>
              <select
                value={stage}
                onChange={(e) => setStage(e.target.value as ReviewStage)}
                className="h-7 rounded-md bg-transparent pl-1.5 font-medium text-ink hover:bg-hover"
              >
                {STAGES.map((s) => (
                  <option key={s} value={s}>
                    {t(`review.stages.${s}`)}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <ul ref={pendingRef} className="mt-1 divide-y divide-line">
            {log.undecided.slice(0, shown).map((work, i) => (
              <PendingRow
                key={work.key}
                work={work}
                onDecide={(decision, reason) => decide(work, i, decision, reason)}
              />
            ))}
          </ul>
          {log.undecided.length > shown && (
            <Button variant="link" className="mt-1 text-[13px]" onClick={() => setShown(shown + PAGE)}>
              {t('review.showMore', { count: Math.min(PAGE, log.undecided.length - shown) })}
            </Button>
          )}
        </section>
      )}

      {log.decisions.length > 0 && (
        <section className="mt-8">
          <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2">
            <h2 className="text-[15px] font-semibold">{t('review.decided')}</h2>
            <Segmented<ReviewDecisionKind>
              label={t('review.decided')}
              value={filter}
              onChange={setFilter}
              options={DECISIONS.map((d) => ({ id: d, label: t(`review.figures.${d}`), count: counts[d] }))}
            />
          </div>
          {decisions.length === 0 && <p className="py-4 text-sm text-ink-2">{t('review.noneHere')}</p>}
          <ul className="mt-1 divide-y divide-line">
            {decisions.map((d) => (
              <li key={d.key} className="group flex items-start justify-between gap-4 py-3">
                <div className="min-w-0">
                  <WorkTitle work={d} />
                  {d.reason && <p className="mt-1 max-w-[68ch] text-[13px] leading-relaxed text-ink-2">{d.reason}</p>}
                  <p className="mt-0.5 flex flex-wrap gap-x-4 text-xs text-ink-3">
                    <span>{t(`review.stages.${d.stage}`)}</span>
                    <When value={d.updated_at} />
                    {agentName(d.created_by) && (
                      <span>{t('agents.addedBy', { actor: agentName(d.created_by) })}</span>
                    )}
                  </p>
                </div>
                <span className="reveal">
                  <ConfirmDelete
                    label={t('review.undo')}
                    confirmLabel={t('review.confirmUndo')}
                    icon={<Undo2 className="size-3.5" />}
                    onConfirm={() => void undo(d.key)}
                  />
                </span>
              </li>
            ))}
          </ul>
        </section>
      )}

      {log.searches.length > 0 && (
        <section className="mt-8">
          <h2 className="text-[15px] font-semibold">{t('review.searches')}</h2>
          <ul className="mt-1 divide-y divide-line">
            {log.searches.map((search) => (
              <SearchRow
                key={search.id}
                search={search}
                repeating={repeating === search.id}
                onRepeat={() => void repeat(search)}
              />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
};
