import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  Bot,
  Check,
  Play,
  Radar,
  RefreshCw,
  ScrollText,
  ShieldCheck,
  Square,
  Trash2,
} from 'lucide-react';
import { api } from '../../services/api';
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
import { Button, ConfirmDelete, IconButton, Segmented, Spinner } from '../common/ui';

type HubTab = 'runs' | 'reviews' | 'watchers' | 'audit';

const STATUS_STYLE: Record<string, string> = {
  queued: 'text-ink-3',
  running: 'text-accent',
  paused_for_approval: 'text-warn',
  completed: 'text-ok',
  failed: 'text-bad',
  cancelled: 'text-ink-3',
};

const RUN_KINDS: AgentRunKind[] = [
  'literature_survey',
  'paper_deep_analysis',
  'sota_synthesis',
  'algorithm_spec',
  'claim_verification',
];

export const AgentHubView: React.FC = () => {
  const { t } = useTranslation();
  const projects = useFoliaStore((s) => s.projects);
  const allPapersById = useFoliaStore((s) => s.allPapersById);
  const activeProjectId = useFoliaStore((s) => s.activeProjectId);
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const refreshAgentBadge = useFoliaStore((s) => s.refreshAgentBadge);
  const notify = useFoliaStore((s) => s.notify);

  const [tab, setTab] = useState<HubTab>('runs');
  const [runs, setRuns] = useState<AgentRun[]>([]);
  const [reviews, setReviews] = useState<PendingReviewItem[]>([]);
  const [watchers, setWatchers] = useState<LiteratureWatcher[]>([]);
  const [audit, setAudit] = useState<AgentAuditEntry[]>([]);
  const [loading, setLoading] = useState(false);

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
      void refreshAgentBadge();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    } finally {
      setLoading(false);
    }
  }, [notify, refreshAgentBadge, t]);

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
        params: { language: 'en' },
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

  const handleReview = async (item: PendingReviewItem, decision: 'accept' | 'reject') => {
    try {
      await api.reviewAgentContribution(item.target_type, item.target_id, decision);
      await loadAll();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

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

  return (
    <main className="flex min-h-0 flex-1 flex-col overflow-y-auto bg-canvas px-6 py-6 sm:px-10">
      <div className="mx-auto w-full max-w-5xl">
        <header className="flex flex-wrap items-center justify-between gap-4 border-b border-line pb-5">
          <div>
            <h1 className="flex items-center gap-2 text-xl font-semibold tracking-[-0.02em]">
              <Bot className="size-5 text-accent" />
              {t('agents.title')}
            </h1>
            <p className="mt-1 text-[13px] text-ink-2">{t('agents.subtitle')}</p>
          </div>
          <div className="flex items-center gap-2">
            <Segmented<HubTab>
              label={t('agents.title')}
              value={tab}
              onChange={setTab}
              options={[
                { id: 'runs', label: `${t('agents.tabs.runs')} (${runs.length})` },
                { id: 'reviews', label: `${t('agents.tabs.reviews')} (${reviews.length})` },
                { id: 'watchers', label: `${t('agents.tabs.watchers')} (${watchers.length})` },
                { id: 'audit', label: t('agents.tabs.audit') },
              ]}
            />
            <IconButton label={t('agents.refresh')} onClick={() => void loadAll()}>
              <RefreshCw className={`size-4 ${loading ? 'animate-spin' : ''}`} />
            </IconButton>
          </div>
        </header>

        {tab === 'runs' && (
          <div className="mt-6 space-y-8">
            <form onSubmit={(e) => void launchRun(e)} className="space-y-3 border-b border-line pb-6">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <select
                  aria-label={t('agents.runKind')}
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
                {needsPaper ? (
                  <select
                    aria-label={t('agents.paper')}
                    value={paperId}
                    onChange={(e) => setPaperId(e.target.value)}
                    className={FIELD}
                  >
                    <option value="">{t('agents.selectPaper')}</option>
                    {papers.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.title}
                      </option>
                    ))}
                  </select>
                ) : (
                  <select
                    aria-label={t('agents.project')}
                    value={projectId}
                    onChange={(e) => setProjectId(e.target.value)}
                    className={FIELD}
                  >
                    {projects.map((p) => (
                      <option key={p.id} value={p.id}>
                        {p.name}
                      </option>
                    ))}
                  </select>
                )}
                <div className="flex items-center gap-2">
                  <div className="w-24 shrink-0">
                    <input
                      type="number"
                      min="0"
                      step="0.1"
                      aria-label={t('agents.budgetCap')}
                      value={budget}
                      onChange={(e) => setBudget(e.target.value)}
                      className={`${FIELD} text-right tabular-nums`}
                      title={t('agents.budgetCap')}
                    />
                  </div>
                  <span className="shrink-0 text-xs text-ink-3">USD</span>
                  <label className="ml-auto flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap text-xs text-ink-2">
                    <input
                      type="checkbox"
                      checked={requireApproval}
                      onChange={(e) => setRequireApproval(e.target.checked)}
                    />
                    {t('agents.requireApproval')}
                  </label>
                </div>
              </div>
              <div className="flex items-center gap-2">
                <input
                  type="text"
                  value={goal}
                  onChange={(e) => setGoal(e.target.value)}
                  placeholder={t('agents.goalPlaceholder')}
                  className={`${FIELD} flex-1`}
                />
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

            {runs.length === 0 ? (
              <p className="py-6 text-[13px] text-ink-2">{t('agents.noRuns')}</p>
            ) : (
              <div className="divide-y divide-line">
                {runs.map((run) => {
                  const expanded = selectedRunId === run.id;
                  const evs = eventsByRun[run.id] || [];
                  return (
                    <article key={run.id} className="py-4">
                      <div className="flex items-start justify-between gap-4">
                        <button
                          type="button"
                          onClick={() => setSelectedRunId(expanded ? null : run.id)}
                          className="min-w-0 flex-1 text-left"
                        >
                          <div className="flex flex-wrap items-center gap-2 text-xs">
                            <span className={`font-medium ${STATUS_STYLE[run.status] || 'text-ink-2'}`}>
                              {t(`agents.status.${run.status}`, { defaultValue: run.status })}
                            </span>
                            <span className="text-ink-3">·</span>
                            <span className="text-ink-2">{t(`agents.kinds.${run.kind}`, { defaultValue: run.kind })}</span>
                            <span className="text-ink-3">·</span>
                            <span className="tabular-nums text-ink-3">
                              ${run.budget_usd_spent.toFixed(4)} / ${run.budget_usd_limit.toFixed(2)}
                            </span>
                            {run.status === 'running' && <Spinner className="size-3 text-accent" />}
                          </div>
                          <p className="mt-1 text-[14px] font-medium text-ink">{run.goal}</p>
                          {run.error_message && (
                            <p className="mt-1 text-xs text-bad">{run.error_message}</p>
                          )}
                          {run.status === 'paused_for_approval' && run.approval_prompt && (
                            <p className="mt-1 text-xs text-warn">{run.approval_prompt}</p>
                          )}
                        </button>
                        <div className="flex shrink-0 items-center gap-1.5">
                          {run.status === 'paused_for_approval' && (
                            <Button
                              variant="primary"
                              className="h-7"
                              icon={<Check className="size-3.5" />}
                              onClick={() => void api.approveAgentRun(run.id).then(loadAll)}
                            >
                              {t('agents.approve')}
                            </Button>
                          )}
                          {(run.status === 'running' || run.status === 'queued' || run.status === 'paused_for_approval') && (
                            <Button
                              className="h-7"
                              icon={<Square className="size-3" />}
                              onClick={() => void api.cancelAgentRun(run.id).then(loadAll)}
                            >
                              {t('agents.cancel')}
                            </Button>
                          )}
                        </div>
                      </div>
                      {expanded && (
                        <div className="mt-3 space-y-2 border-l-2 border-line pl-4 text-xs">
                          {evs.length > 0 && (
                            <ul className="space-y-1 font-mono text-[11.5px] text-ink-2">
                              {evs.map((ev) => (
                                <li key={ev.id}>
                                  <span className="text-ink-3">#{ev.seq} [{ev.event_type}]</span> {ev.message}
                                </li>
                              ))}
                            </ul>
                          )}
                          {Object.keys(run.result || {}).length > 0 && (
                            <pre className="max-h-64 overflow-auto rounded-md bg-rail p-3 font-mono text-[11px] leading-relaxed">
                              {JSON.stringify(run.result, null, 2)}
                            </pre>
                          )}
                        </div>
                      )}
                    </article>
                  );
                })}
              </div>
            )}
          </div>
        )}

        {tab === 'reviews' && (
          <div className="mt-6">
            {reviews.length === 0 ? (
              <p className="py-6 text-[13px] text-ink-2">
                <ShieldCheck className="mr-1.5 inline size-4 text-ok" />
                {t('agents.noReviews')}
              </p>
            ) : (
              <div className="divide-y divide-line">
                {reviews.map((item) => (
                  <article key={`${item.target_type}:${item.target_id}`} className="flex items-start justify-between gap-4 py-4">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2 text-xs text-ink-3">
                        <span className="font-mono text-accent">{item.created_by}</span>
                        <span>·</span>
                        <span>{item.target_type === 'living_block' ? t('agents.livingBlock') : t('agents.studioArtifact')}</span>
                        {item.paper_title && (
                          <>
                            <span>·</span>
                            <button
                              type="button"
                              onClick={() => openPaperTab(item.paper_id)}
                              className="truncate text-ink-2 hover:text-accent hover:underline"
                            >
                              {item.paper_title}
                            </button>
                          </>
                        )}
                      </div>
                      <h3 className="mt-1 text-[14px] font-medium">{item.title}</h3>
                      {item.preview && <p className="mt-1 line-clamp-2 text-[13px] text-ink-2">{item.preview}</p>}
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <Button
                        variant="primary"
                        className="h-7"
                        icon={<Check className="size-3.5" />}
                        onClick={() => void handleReview(item, 'accept')}
                      >
                        {t('agents.accept')}
                      </Button>
                      <Button
                        className="h-7 text-bad"
                        icon={<Trash2 className="size-3.5" />}
                        onClick={() => void handleReview(item, 'reject')}
                      >
                        {t('agents.discard')}
                      </Button>
                    </div>
                  </article>
                ))}
              </div>
            )}
          </div>
        )}

        {tab === 'watchers' && (
          <div className="mt-6 space-y-8">
            <form onSubmit={(e) => void createWatcher(e)} className="flex flex-wrap items-center gap-2.5 border-b border-line pb-6">
              <div className="min-w-44 flex-[1_1_180px]">
                <input
                  type="text"
                  value={wName}
                  onChange={(e) => setWName(e.target.value)}
                  placeholder={t('agents.watcherName')}
                  className={FIELD}
                />
              </div>
              <div className="min-w-60 flex-[2_1_280px]">
                <input
                  type="text"
                  value={wQuery}
                  onChange={(e) => setWQuery(e.target.value)}
                  placeholder={t('agents.watcherQuery')}
                  className={FIELD}
                />
              </div>
              <div className="flex shrink-0 items-center gap-2">
                <div className="w-[72px] shrink-0">
                  <input
                    type="number"
                    min={1}
                    max={720}
                    aria-label={t('agents.intervalHours')}
                    value={wInterval}
                    onChange={(e) => setWInterval(e.target.value)}
                    className={`${FIELD} text-right tabular-nums`}
                    title={t('agents.intervalHours')}
                  />
                </div>
                <span className="text-xs text-ink-3">h</span>
                <label className="flex shrink-0 cursor-pointer items-center gap-1.5 whitespace-nowrap px-1 text-xs text-ink-2">
                  <input
                    type="checkbox"
                    checked={wAutoImport}
                    onChange={(e) => setWAutoImport(e.target.checked)}
                  />
                  {t('agents.autoImport')}
                </label>
                <Button type="submit" variant="primary" disabled={!wName.trim() || !wQuery.trim()}>
                  {t('library.create')}
                </Button>
              </div>
            </form>

            {watchers.length === 0 ? (
              <p className="py-6 text-[13px] text-ink-2">
                <Radar className="mr-1.5 inline size-4 text-ink-3" />
                {t('agents.noWatchers')}
              </p>
            ) : (
              <div className="divide-y divide-line">
                {watchers.map((w) => (
                  <article key={w.id} className="flex items-start justify-between gap-4 py-4">
                    <div className="min-w-0 flex-1">
                      <div className="text-[14px] font-medium">{w.name}</div>
                      <div className="mt-0.5 text-xs text-ink-2">
                        {w.query} · {t('agents.everyHours', { hours: w.interval_hours })}
                        {w.last_run_at && ` · ${t('agents.lastRun')}: ${w.last_run_at}`}
                      </div>
                      {w.last_result?.new_count != null && (
                        <div className="mt-1 text-xs text-ink-3">
                          {t('agents.watcherFound', { count: w.last_result.new_count })}
                        </div>
                      )}
                    </div>
                    <div className="flex shrink-0 items-center gap-2">
                      <Button className="h-7" icon={<Play className="size-3.5" />} onClick={() => void runWatcherNow(w)}>
                        {t('agents.runNow')}
                      </Button>
                      <ConfirmDelete
                        label={t('library.delete')}
                        confirmLabel={t('library.confirmDelete')}
                        onConfirm={() => void api.deleteWatcher(w.id).then(loadAll)}
                      />
                    </div>
                  </article>
                ))}
              </div>
            )}
          </div>
        )}

        {tab === 'audit' && (
          <div className="mt-6">
            {audit.length === 0 ? (
              <p className="py-6 text-[13px] text-ink-2">
                <ScrollText className="mr-1.5 inline size-4 text-ink-3" />
                {t('agents.noAudit')}
              </p>
            ) : (
              <table className="w-full text-left text-xs">
                <thead>
                  <tr className="border-b border-line text-ink-3">
                    <th className="py-2 font-normal">{t('agents.auditCols.time')}</th>
                    <th className="py-2 font-normal">{t('agents.auditCols.actor')}</th>
                    <th className="py-2 font-normal">{t('agents.auditCols.action')}</th>
                    <th className="py-2 font-normal">{t('agents.auditCols.summary')}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-line">
                  {audit.map((row) => (
                    <tr key={row.id}>
                      <td className="whitespace-nowrap py-2 pr-3 tabular-nums text-ink-3">{row.created_at}</td>
                      <td className="whitespace-nowrap py-2 pr-3 font-mono text-ink-2">
                        {row.actor_type}:{row.actor_name}
                      </td>
                      <td className="whitespace-nowrap py-2 pr-3 font-mono text-accent">{row.action}</td>
                      <td className="py-2 text-ink-2">{row.summary}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </div>
    </main>
  );
};
