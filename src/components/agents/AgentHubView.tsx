import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Ban,
  Check,
  ChevronDown,
  CircleAlert,
  CircleCheck,
  CirclePause,
  Clock,
  Play,
  RefreshCw,
  Square,
  X,
} from 'lucide-react';
import { api } from '../../services/api';
import { formatAgo, formatCost, parseTimestamp } from '../../services/usage';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type {
  AgentAuditEntry,
  AgentEvent,
  AgentRun,
  AgentRunKind,
  LiteratureWatcher,
  PendingReviewItem,
} from '../../types/folia';
import { FIELD } from '../common/field';
import {
  Button,
  ConfirmDelete,
  EmptyState,
  ErrorNotice,
  Field,
  IconButton,
  PageHeader,
  Segmented,
  SkeletonPapers,
  Spinner,
} from '../common/ui';
import { RunOutcome } from './RunOutcome';

type HubTab = 'runs' | 'reviews' | 'watchers' | 'audit';

/** Each state has its own shape as well as its own colour. */
const STATUS: Record<string, { tone: string; icon: React.ReactNode }> = {
  queued: { tone: 'text-ink-2', icon: <Clock className="size-3.5" /> },
  running: { tone: 'text-accent', icon: <Spinner className="size-3.5 text-accent" /> },
  paused_for_approval: { tone: 'text-warn', icon: <CirclePause className="size-3.5" /> },
  completed: { tone: 'text-ok', icon: <CircleCheck className="size-3.5" /> },
  failed: { tone: 'text-bad', icon: <CircleAlert className="size-3.5" /> },
  cancelled: { tone: 'text-ink-2', icon: <Ban className="size-3.5" /> },
};

const RUN_KINDS: AgentRunKind[] = [
  'literature_survey',
  'paper_deep_analysis',
  'sota_synthesis',
  'algorithm_spec',
  'claim_verification',
];

/** `2 hours ago`, with the exact moment on hover. */
const When: React.FC<{ value: string }> = ({ value }) => {
  const { i18n } = useTranslation();
  const ms = parseTimestamp(value);
  if (ms == null) return null;
  return (
    <time dateTime={new Date(ms).toISOString()} data-tip={new Date(ms).toLocaleString(i18n.language)}>
      {formatAgo(ms, i18n.language)}
    </time>
  );
};

export const AgentHubView: React.FC = () => {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const projects = useFoliaStore((s) => s.projects);
  const allPapersById = useFoliaStore((s) => s.allPapersById);
  const activeProjectId = useFoliaStore((s) => s.activeProjectId);
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const refreshAgentBadge = useFoliaStore((s) => s.refreshAgentBadge);
  const notify = useFoliaStore((s) => s.notify);
  const aiLanguage = useFoliaStore((s) => String(s.settings?.ai_language || s.uiLanguage));

  const [tab, setTab] = useState<HubTab>('runs');
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [reviews, setReviews] = useState<PendingReviewItem[]>([]);
  const [watchers, setWatchers] = useState<LiteratureWatcher[]>([]);
  const [audit, setAudit] = useState<AgentAuditEntry[]>([]);
  const [loading, setLoading] = useState(true);
  const [loaded, setLoaded] = useState(false);
  const [loadError, setLoadError] = useState('');

  // Live SSE events for selected run
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [eventsByRun, setEventsByRun] = useState<Record<string, AgentEvent[]>>({});
  const unsubRef = useRef<(() => void) | null>(null);

  // Launcher state
  const [kind, setKind] = useState<AgentRunKind>('literature_survey');
  const [goal, setGoal] = useState('');
  const [projectId, setProjectId] = useState(activeProjectId || '');
  const [paperId, setPaperId] = useState('');
  const [budget, setBudget] = useState('1.0');
  const [requireApproval, setRequireApproval] = useState(false);
  const [launching, setLaunching] = useState(false);

  // Watcher form
  const [wName, setWName] = useState('');
  const [wQuery, setWQuery] = useState('');
  const [wInterval, setWInterval] = useState('168');
  const [wAutoImport, setWAutoImport] = useState(false);

  const papers = Object.values(allPapersById);

  useEffect(() => {
    if (!projectId && activeProjectId) setProjectId(activeProjectId);
  }, [activeProjectId, projectId]);

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [r, rev, w, a] = await Promise.all([
        api.listAgentRuns(),
        api.listPendingAgentReviews(),
        api.listWatchers(),
        api.listAgentAudit(100),
      ]);
      setRuns(r);
      setReviews(rev.items || []);
      setWatchers(w);
      setAudit(a);
      setLoaded(true);
      setLoadError('');
      void refreshAgentBadge();
    } catch (err: any) {
      setLoadError(err?.message || t('app.requestFailed'));
    } finally {
      setLoading(false);
    }
  }, [refreshAgentBadge, t]);

  /** Runs a change and brings the lists up to date; a failure is said, not swallowed. */
  const act = async (change: () => Promise<unknown>) => {
    try {
      await change();
      await loadAll();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  useEffect(() => {
    unsubRef.current?.();
    if (!selectedRunId) return;
    setEventsByRun((prev) => ({ ...prev, [selectedRunId]: [] }));
    unsubRef.current = api.subscribeAgentRunEvents(selectedRunId, (ev) => {
      setEventsByRun((prev) => {
        const list = prev[selectedRunId] || [];
        if (list.some((x) => x.seq === ev.seq)) return prev;
        return { ...prev, [selectedRunId]: [...list, ev] };
      });
      if (['completed', 'failed', 'cancelled', 'paused_for_approval'].includes(ev.event_type)) {
        void loadAll();
      }
    });
    return () => {
      unsubRef.current?.();
      unsubRef.current = null;
    };
  }, [selectedRunId, loadAll]);

  const launchRun = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!goal.trim()) return;
    setLaunching(true);
    try {
      const created = await api.createAgentRun({
        kind,
        goal: goal.trim(),
        project_id: projectId || activeProjectId || '',
        paper_id: paperId,
        requires_approval: requireApproval,
        budget_usd_limit: Math.max(0, Number(budget) || 0),
        params: { language: aiLanguage },
      });
      setGoal('');
      setSelectedRunId(created.id);
      await loadAll();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    } finally {
      setLaunching(false);
    }
  };

  const handleReview = (item: PendingReviewItem, decision: 'accept' | 'reject') =>
    act(() => api.reviewAgentContribution(item.target_type, item.target_id, decision));

  const createWatcher = async (e: React.FormEvent) => {
    e.preventDefault();
    const pid = projectId || activeProjectId || projects[0]?.id;
    if (!pid || !wName.trim() || !wQuery.trim()) return;
    try {
      await api.createWatcher({
        project_id: pid,
        name: wName.trim(),
        query: wQuery.trim(),
        interval_hours: Math.max(1, Number(wInterval) || 168),
        auto_import: wAutoImport,
      });
      setWName('');
      setWQuery('');
      await loadAll();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const runWatcherNow = async (watcher: LiteratureWatcher) => {
    try {
      const run = await api.triggerWatcher(watcher.id);
      setTab('runs');
      setSelectedRunId(run.id);
      await loadAll();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const needsPaper = kind === 'paper_deep_analysis' || kind === 'algorithm_spec';

  const projectSelect = (
    <Field label={t('agents.project')}>
      {(field) => (
        <select {...field} value={projectId} onChange={(e) => setProjectId(e.target.value)} className={FIELD}>
          {projects.map((p) => (
            <option key={p.id} value={p.id}>
              {p.name}
            </option>
          ))}
        </select>
      )}
    </Field>
  );

  return (
    <main className="min-h-0 flex-1 overflow-y-auto">
      <div className="mx-auto max-w-5xl px-5 pb-24 pt-6 sm:px-8 md:pt-9 lg:px-12" aria-busy={loading}>
        <PageHeader
          title={t('agents.title')}
          actions={
            <IconButton label={t('agents.refresh')} disabled={loading} onClick={() => void loadAll()}>
              <RefreshCw className={`size-4 ${loading ? 'animate-spin' : ''}`} />
            </IconButton>
          }
        >
          {t('agents.subtitle')}
        </PageHeader>

        <div className="mt-6 max-w-full overflow-x-auto pb-px">
          <Segmented<HubTab>
            label={t('agents.title')}
            value={tab}
            onChange={setTab}
            options={[
              { id: 'runs', label: t('agents.tabs.runs'), count: runs.length || undefined },
              { id: 'reviews', label: t('agents.tabs.reviews'), count: reviews.length || undefined },
              { id: 'watchers', label: t('agents.tabs.watchers'), count: watchers.length || undefined },
              { id: 'audit', label: t('agents.tabs.audit') },
            ]}
          />
        </div>

        {loadError && (
          <ErrorNotice
            className="mt-6"
            title={t('agents.loadFailed')}
            message={loadError}
            action={
              <Button variant="outline" size="sm" busy={loading} onClick={() => void loadAll()}>
                {t('app.retry')}
              </Button>
            }
          />
        )}

        {tab === 'runs' && (
          <>
            <form onSubmit={(e) => void launchRun(e)} className="mt-6 space-y-4 border-b border-line pb-7">
              <Field label={t('agents.goal')}>
                {(field) => (
                  <input
                    {...field}
                    type="text"
                    value={goal}
                    onChange={(e) => setGoal(e.target.value)}
                    placeholder={t('agents.goalPlaceholder')}
                    className={FIELD}
                  />
                )}
              </Field>
              <div className="grid gap-4 sm:grid-cols-[1fr_1fr_9rem]">
                <Field label={t('agents.runKind')}>
                  {(field) => (
                    <select
                      {...field}
                      value={kind}
                      onChange={(e) => setKind(e.target.value as AgentRunKind)}
                      className={FIELD}
                    >
                      {RUN_KINDS.map((k) => (
                        <option key={k} value={k}>
                          {t(`agents.kinds.${k}`)}
                        </option>
                      ))}
                    </select>
                  )}
                </Field>
                {needsPaper ? (
                  <Field label={t('agents.paper')}>
                    {(field) => (
                      <select {...field} value={paperId} onChange={(e) => setPaperId(e.target.value)} className={FIELD}>
                        <option value="">{t('agents.selectPaper')}</option>
                        {papers.map((p) => (
                          <option key={p.id} value={p.id}>
                            {p.title}
                          </option>
                        ))}
                      </select>
                    )}
                  </Field>
                ) : (
                  projectSelect
                )}
                <Field label={t('agents.budgetCap')}>
                  {(field) => (
                    <input
                      {...field}
                      type="number"
                      min="0"
                      step="0.1"
                      inputMode="decimal"
                      value={budget}
                      onChange={(e) => setBudget(e.target.value)}
                      className={`${FIELD} tabular-nums`}
                    />
                  )}
                </Field>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <label className="flex cursor-pointer items-center gap-2 text-[13px] text-ink-2">
                  <input
                    type="checkbox"
                    checked={requireApproval}
                    onChange={(e) => setRequireApproval(e.target.checked)}
                  />
                  {t('agents.requireApproval')}
                </label>
                <Button
                  type="submit"
                  variant="primary"
                  busy={launching}
                  disabled={!goal.trim() || (needsPaper && !paperId)}
                  icon={<Play className="size-3.5" />}
                >
                  {t('agents.startRun')}
                </Button>
              </div>
            </form>

            {!loaded ? (
              !loadError && <SkeletonPapers className="mt-2" />
            ) : runs.length === 0 ? (
              <EmptyState title={t('agents.noRunsTitle')}>{t('agents.noRuns')}</EmptyState>
            ) : (
              <ul className="divide-y divide-line">
                {runs.map((run) => {
                  const expanded = selectedRunId === run.id;
                  const evs = eventsByRun[run.id] || [];
                  const status = STATUS[run.status] || STATUS.queued;
                  const live = ['running', 'queued', 'paused_for_approval'].includes(run.status);
                  return (
                    <li key={run.id} className="py-4">
                      <div className="flex flex-wrap items-start justify-between gap-x-4 gap-y-2">
                        <div className="min-w-0 flex-[1_1_20rem]">
                          <h2 className="text-[15px] font-medium leading-snug">
                            <button
                              type="button"
                              aria-expanded={expanded}
                              onClick={() => setSelectedRunId(expanded ? null : run.id)}
                              className="group/run flex w-full items-start gap-1.5 rounded-sm text-left hover:text-accent"
                            >
                              <span className="min-w-0">{run.goal}</span>
                              <ChevronDown
                                aria-hidden
                                className={`mt-0.5 size-4 shrink-0 text-ink-3 transition-transform ${expanded ? 'rotate-180' : ''}`}
                              />
                            </button>
                          </h2>
                          <div className="mt-1.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-2">
                            <span className={`inline-flex items-center gap-1.5 font-medium ${status.tone}`}>
                              {status.icon}
                              {t(`agents.status.${run.status}`, { defaultValue: run.status })}
                            </span>
                            <span>{t(`agents.kinds.${run.kind}`, { defaultValue: run.kind })}</span>
                            <span className="tabular-nums">
                              {run.budget_usd_limit > 0
                                ? t('agents.spentOf', {
                                    spent: formatCost(run.budget_usd_spent, locale),
                                    limit: formatCost(run.budget_usd_limit, locale),
                                  })
                                : formatCost(run.budget_usd_spent, locale)}
                            </span>
                            <span className="text-ink-3">
                              <When value={run.created_at} />
                            </span>
                          </div>
                          {run.error_message && (
                            <p className="mt-2 max-w-[72ch] break-words text-[13px] text-bad">{run.error_message}</p>
                          )}
                          {run.status === 'paused_for_approval' && run.approval_prompt && (
                            <p className="mt-2 max-w-[72ch] text-[13px] text-ink">{run.approval_prompt}</p>
                          )}
                        </div>
                        {live && (
                          <div className="flex shrink-0 items-center gap-1.5">
                            {run.status === 'paused_for_approval' && (
                              <Button
                                variant="outline"
                                size="sm"
                                icon={<Check className="size-3.5" />}
                                onClick={() => void act(() => api.approveAgentRun(run.id))}
                              >
                                {t('agents.approve')}
                              </Button>
                            )}
                            <Button
                              size="sm"
                              icon={<Square className="size-3" />}
                              onClick={() => void act(() => api.cancelAgentRun(run.id))}
                            >
                              {t('agents.cancel')}
                            </Button>
                          </div>
                        )}
                      </div>
                      {expanded && (
                        <div className="fade-in mt-4 space-y-5 rounded-lg bg-rail/70 p-4">
                          <RunOutcome run={run} />
                          {evs.length > 0 && (
                            <section>
                              <h3 className="text-xs font-medium text-ink-2">{t('agents.outcome.steps')}</h3>
                              <ol
                                className="mt-1.5 space-y-1 text-[12.5px] leading-relaxed text-ink-2"
                                aria-live={live ? 'polite' : undefined}
                              >
                                {evs.map((ev) => (
                                  <li key={ev.id} className="flex gap-3">
                                    <span className="w-5 shrink-0 text-right tabular-nums text-ink-3">{ev.seq}</span>
                                    <span className="min-w-0 break-words">{ev.message}</span>
                                  </li>
                                ))}
                              </ol>
                            </section>
                          )}
                          {evs.length === 0 && !Object.keys({ ...run.result, ...run.checkpoint }).length && (
                            <p className="text-[13px] text-ink-2">{t('agents.outcome.nothingYet')}</p>
                          )}
                        </div>
                      )}
                    </li>
                  );
                })}
              </ul>
            )}
          </>
        )}

        {tab === 'reviews' &&
          (!loaded ? (
            !loadError && <SkeletonPapers className="mt-2" />
          ) : reviews.length === 0 ? (
            <EmptyState title={t('agents.noReviewsTitle')}>{t('agents.noReviews')}</EmptyState>
          ) : (
            <ul className="mt-2 divide-y divide-line">
              {reviews.map((item) => (
                <li
                  key={`${item.target_type}:${item.target_id}`}
                  className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3 py-5"
                >
                  <div className="min-w-0 flex-[1_1_20rem]">
                    <h2 className="text-[15px] font-medium leading-snug">{item.title}</h2>
                    <div className="mt-1 flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-ink-2">
                      <span>
                        {item.target_type === 'living_block' ? t('agents.livingBlock') : t('agents.studioArtifact')}
                      </span>
                      <span>{t('agents.addedBy', { actor: item.created_by })}</span>
                      {item.paper_title && (
                        <Button variant="link" size="sm" className="min-w-0 max-w-full shrink" onClick={() => openPaperTab(item.paper_id)}>
                          <span className="truncate">{item.paper_title}</span>
                        </Button>
                      )}
                    </div>
                    {item.preview && (
                      <p className="mt-2 line-clamp-3 max-w-[72ch] text-[13px] leading-relaxed text-ink-2">{item.preview}</p>
                    )}
                  </div>
                  <div className="flex shrink-0 items-center gap-1.5">
                    <Button
                      variant="outline"
                      size="sm"
                      icon={<Check className="size-3.5" />}
                      onClick={() => void handleReview(item, 'accept')}
                    >
                      {t('agents.accept')}
                    </Button>
                    <Button
                      variant="danger"
                      size="sm"
                      icon={<X className="size-3.5" />}
                      onClick={() => void handleReview(item, 'reject')}
                    >
                      {t('agents.discard')}
                    </Button>
                  </div>
                </li>
              ))}
            </ul>
          ))}

        {tab === 'watchers' && (
          <>
            <form onSubmit={(e) => void createWatcher(e)} className="mt-6 space-y-4 border-b border-line pb-7">
              <Field label={t('agents.watcherQuery')}>
                {(field) => (
                  <input
                    {...field}
                    type="text"
                    value={wQuery}
                    onChange={(e) => setWQuery(e.target.value)}
                    placeholder={t('agents.watcherQueryPlaceholder')}
                    className={FIELD}
                  />
                )}
              </Field>
              <div className="grid gap-4 sm:grid-cols-[1fr_1fr_9rem]">
                <Field label={t('agents.watcherName')}>
                  {(field) => (
                    <input
                      {...field}
                      type="text"
                      value={wName}
                      onChange={(e) => setWName(e.target.value)}
                      className={FIELD}
                    />
                  )}
                </Field>
                {projectSelect}
                <Field label={t('agents.intervalHours')}>
                  {(field) => (
                    <input
                      {...field}
                      type="number"
                      min={1}
                      max={720}
                      value={wInterval}
                      onChange={(e) => setWInterval(e.target.value)}
                      className={`${FIELD} tabular-nums`}
                    />
                  )}
                </Field>
              </div>
              <div className="flex flex-wrap items-center justify-between gap-3">
                <label className="flex cursor-pointer items-center gap-2 text-[13px] text-ink-2">
                  <input type="checkbox" checked={wAutoImport} onChange={(e) => setWAutoImport(e.target.checked)} />
                  {t('agents.autoImport')}
                </label>
                <Button type="submit" variant="primary" disabled={!wName.trim() || !wQuery.trim()}>
                  {t('agents.createWatcher')}
                </Button>
              </div>
            </form>

            {!loaded ? (
              !loadError && <SkeletonPapers className="mt-2" />
            ) : watchers.length === 0 ? (
              <EmptyState title={t('agents.noWatchersTitle')}>{t('agents.noWatchers')}</EmptyState>
            ) : (
              <ul className="divide-y divide-line">
                {watchers.map((w) => (
                  <li key={w.id} className="flex flex-wrap items-start justify-between gap-x-4 gap-y-3 py-4">
                    <div className="min-w-0 flex-[1_1_20rem]">
                      <h2 className="text-[15px] font-medium leading-snug">{w.name}</h2>
                      <p className="mt-0.5 text-[13px] text-ink-2">{w.query}</p>
                      <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs text-ink-3">
                        <span>{t('agents.everyHours', { hours: w.interval_hours })}</span>
                        {w.last_run_at && (
                          <span>
                            {t('agents.lastRun')}: <When value={w.last_run_at} />
                          </span>
                        )}
                        {w.last_result?.new_count != null && (
                          <span className={w.last_result.new_count > 0 ? 'text-accent' : undefined}>
                            {t('agents.watcherFound', { count: w.last_result.new_count })}
                          </span>
                        )}
                      </div>
                    </div>
                    <div className="flex shrink-0 items-center gap-1.5">
                      <Button
                        variant="outline"
                        size="sm"
                        icon={<Play className="size-3.5" />}
                        onClick={() => void runWatcherNow(w)}
                      >
                        {t('agents.runNow')}
                      </Button>
                      <ConfirmDelete
                        label={t('library.delete')}
                        confirmLabel={t('library.confirmDelete')}
                        onConfirm={() => void act(() => api.deleteWatcher(w.id))}
                      />
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </>
        )}

        {tab === 'audit' &&
          (!loaded ? (
            !loadError && <SkeletonPapers className="mt-2" />
          ) : audit.length === 0 ? (
            <EmptyState title={t('agents.noAuditTitle')}>{t('agents.noAudit')}</EmptyState>
          ) : (
            <div
              className="mt-6 overflow-x-auto"
              tabIndex={0}
              role="region"
              aria-label={t('agents.tabs.audit')}
            >
              <table className="w-full min-w-[40rem] text-left text-[13px]">
                <thead>
                  <tr className="border-b border-line text-xs text-ink-2">
                    {(['time', 'actor', 'action', 'summary'] as const).map((col) => (
                      <th key={col} scope="col" className="py-2 pr-4 font-medium last:pr-0">
                        {t(`agents.auditCols.${col}`)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {audit.map((row) => (
                    <tr key={row.id} className="align-baseline">
                      <td className="whitespace-nowrap py-2 pr-4 text-xs text-ink-3">
                        <When value={row.created_at} />
                      </td>
                      <td className="whitespace-nowrap py-2 pr-4">{row.actor_name}</td>
                      <td className="whitespace-nowrap py-2 pr-4 font-mono text-xs text-ink-2">{row.action}</td>
                      <td className="py-2 text-ink-2">{row.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ))}
      </div>
    </main>
  );
};
