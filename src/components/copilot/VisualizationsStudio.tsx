import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RefreshCw } from 'lucide-react';
import { api, shareInflight } from '../../services/api';
import { isLocalOutput, isMetadataOnly } from '../../services/paper';
import { currentVersion } from '../../services/studio';
import { NEW_ARTIFACT, useFoliaStore } from '../../stores/useFoliaStore';
import type {
  AlgorithmTraceData,
  ArchitectureFlowData,
  LanguageCode,
  MicroSimData,
  Paper,
  PaperFigure,
  PaperSection,
  PrerequisiteGraphData,
  ReviewerAuditData,
  StudioArtifactKind,
  StudioLaunchDraft,
  StudioTab,
  TableChartData,
} from '../../types/folia';
import { AttachPdfButton } from '../common/AttachPdfButton';
import { ErrorBoundary } from '../common/ErrorBoundary';
import { FIELD } from '../common/field';
import { Button, EmptyState, ErrorNotice, Field, IconButton, Segmented, SkeletonLines } from '../common/ui';
import { ArtifactBody } from './ArtifactBody';
import { ArtifactComposer, type ComposerRequest } from './ArtifactComposer';
import { ArtifactPills, ExportMenu, JobStatus, NewArtifactButton, PinMenu, VersionSwitcher } from './ArtifactControls';
import { RefineBar } from './RefineBar';
import { stripTab } from './stripTab';
import { useArtifacts } from './useArtifacts';

interface StudioProps {
  paper: Paper;
  sections: PaperSection[];
  figures: PaperFigure[];
  lang: LanguageCode;
  onLangChange: (lang: LanguageCode) => void;
  onBlocksChanged: () => Promise<void>;
  onJumpToPage: (page: number) => void;
}

interface Results {
  architecture: ArchitectureFlowData;
  algorithm: AlgorithmTraceData;
  prereq: PrerequisiteGraphData;
  table_chart: TableChartData;
  micro_sim: MicroSimData;
  reviewer2: ReviewerAuditData;
}

type Entry<K extends StudioTab> = { status: 'loading' | 'ready' | 'error'; data?: Results[K]; error?: string };
type Entries = { [K in StudioTab]?: Entry<K> };

const TABS: StudioTab[] = ['architecture', 'algorithm', 'prereq', 'table_chart', 'micro_sim', 'reviewer2'];

/** These need the reader to say what they want first; the rest start on their own. */
const ON_REQUEST: StudioTab[] = ['table_chart', 'micro_sim'];

export const VisualizationsStudio: React.FC<StudioProps> = ({
  paper,
  sections,
  figures,
  lang,
  onLangChange,
  onBlocksChanged,
  onJumpToPage,
}) => {
  const { t } = useTranslation();
  const {
    studioTab,
    setStudioTab,
    studioSeed,
    studioView,
    setStudioView,
    studioDraft,
    consumeStudioDraft,
    viewMode,
    activeSectionKey,
    setSettingsOpen,
    notify,
  } = useFoliaStore();
  const [entries, setEntries] = useState<Entries>({});
  const [tableText, setTableText] = useState('');
  const [simTopic, setSimTopic] = useState('');
  const sequence = useRef<Partial<Record<StudioTab, number>>>({});
  const stub = isMetadataOnly(paper);
  const inStudio = viewMode === 'studio';
  const canvasRef = useRef<HTMLDivElement>(null);

  const run = useCallback(
    async (tab: StudioTab, force = false, topicOverride?: string) => {
      const mine = (sequence.current[tab] || 0) + 1;
      sequence.current[tab] = mine;
      const isCurrent = () => sequence.current[tab] === mine;
      setEntries((prev) => ({ ...prev, [tab]: { ...prev[tab], status: 'loading' } }));
      const effectiveTopic = (topicOverride !== undefined ? topicOverride : simTopic).trim();
      const options = { language: lang, force };
      const jobs: { [K in StudioTab]: () => Promise<Results[K]> } = {
        architecture: () => api.vizArchitectureFlow(paper.id, options),
        algorithm: () => api.vizAlgorithmTrace(paper.id, options),
        prereq: () => api.vizPrerequisiteGraph(paper.id, options),
        table_chart: () => api.vizTableChart(paper.id, { table_text: tableText.trim(), ...options }),
        micro_sim: () => api.vizMicroSim(paper.id, { topic: effectiveTopic, ...options }),
        reviewer2: () => api.reviewer2Audit(paper.id, options),
      };
      try {
        const job = jobs[tab] as () => Promise<Results[StudioTab]>;
        // What the reader typed is theirs alone; an empty request is the same work the Living Paper may be doing.
        const custom = (tab === 'table_chart' && tableText.trim()) || (tab === 'micro_sim' && effectiveTopic);
        const data = custom
          ? await job()
          : await shareInflight(`studio|${tab}|${paper.id}|${lang}|${force}`, job);
        if (isCurrent()) setEntries((prev) => ({ ...prev, [tab]: { status: 'ready', data } }));
      } catch (err: any) {
        if (isCurrent()) setEntries((prev) => ({ ...prev, [tab]: { status: 'error', error: err?.message } }));
      }
    },
    [paper.id, lang, tableText, simTopic]
  );

  // Another reading language means another set of results.
  const [shownLang, setShownLang] = useState(lang);
  if (shownLang !== lang) {
    setShownLang(lang);
    setEntries({});
  }

  const entry = entries[studioTab];
  useEffect(() => {
    if (inStudio && studioView === null && !stub && !entry && !ON_REQUEST.includes(studioTab)) void run(studioTab);
  }, [inStudio, studioView, stub, entry, studioTab, run]);

  // "Open in Studio" from an inline card opens the cached full-screen visual instead of an empty form.
  const lastSeed = useRef<number>(0);
  useEffect(() => {
    if (!studioSeed || studioSeed.token === lastSeed.current || viewMode !== 'studio' || stub) return;
    lastSeed.current = studioSeed.token;
    if (studioSeed.tab === 'micro_sim' && studioSeed.topic !== undefined) setSimTopic(studioSeed.topic);
    void run(studioSeed.tab, false, studioSeed.topic);
  }, [studioSeed, viewMode, stub, run]);

  /* ----- Saved artifacts ----- */

  const fetchList = useCallback(() => api.listPaperArtifacts(paper.id), [paper.id]);
  const library = useArtifacts({
    fetchList,
    active: inStudio,
    onBuilt: (jobId, built) => {
      if (useFoliaStore.getState().studioView === jobId) setStudioView(built.id);
    },
  });

  // The composer stays mounted behind other tabs, so a half-written request survives a look around.
  const [composer, setComposer] = useState<{ draft: Omit<StudioLaunchDraft, 'token'> | null; key: number }>({
    draft: null,
    key: 0,
  });
  const openComposer = useCallback(
    (draft: Omit<StudioLaunchDraft, 'token'> | null) => setComposer((prev) => ({ draft, key: prev.key + 1 })),
    []
  );

  const { build } = library;
  const create = useCallback(
    (request: ComposerRequest) => {
      const { kind, prompt = '', scope_type, scope_ref, crop } = request;
      return build({
        kind,
        prompt,
        draft: request,
        run: () =>
          api.createPaperArtifact(paper.id, {
            kind,
            prompt,
            scope_type,
            scope_ref,
            crop_text: crop?.text.slice(0, 40000) || undefined,
            crop_image_base64: crop?.imageBase64 || undefined,
            language: lang,
          }),
      });
    },
    [build, paper.id, lang]
  );

  // Requests handed over by a block, an algorithm line, a selection or a capture. Each is taken once.
  const lastDraft = useRef(0);
  useEffect(() => {
    if (!studioDraft || studioDraft.token === lastDraft.current || !inStudio) return;
    lastDraft.current = studioDraft.token;
    consumeStudioDraft();
    if (stub) return;
    if (studioDraft.autoRun) setStudioView(create({ ...studioDraft, kind: studioDraft.kind || 'custom_lab' }));
    else openComposer(studioDraft);
  }, [studioDraft, inStudio, stub, consumeStudioDraft, create, openComposer, setStudioView]);

  const loading = entry?.status === 'loading';
  const composing = studioView === NEW_ARTIFACT;
  const job = library.jobs.find((j) => j.id === studioView);
  const artifact = library.artifacts.find((a) => a.id === studioView);
  const presetKey = `preset:${studioTab}`;

  /** What fills the canvas, whether it is a preset or a saved artifact. */
  const shown: { key: string; kind: StudioArtifactKind; title: string; data: Record<string, any> } | null = artifact
    ? {
        key: `${artifact.id}:${artifact.current_version}`,
        kind: artifact.kind,
        title: artifact.title,
        data: currentVersion(artifact)?.data || {},
      }
    : studioView === null && entry?.data && !(loading && ON_REQUEST.includes(studioTab))
      ? {
          key: presetKey,
          kind: studioTab,
          title: ('title' in entry.data && entry.data.title) || t(`studio.${studioTab}`),
          data: entry.data,
        }
      : null;

  /** Saves the preset on screen as an artifact of its own, already refined if the reader asked for a change. */
  const promote = async (instruction?: string) => {
    if (!shown) return null;
    const saved = await library.guard(presetKey, () =>
      api.createPaperArtifact(paper.id, {
        kind: shown.kind,
        title: shown.title.slice(0, 200),
        initial_data: shown.data,
        refine_instruction: instruction,
        language: lang,
      })
    );
    if (!saved) {
      // The original may have been stored before the refinement failed.
      library.reload();
      return null;
    }
    library.upsert(saved);
    const now = useFoliaStore.getState();
    if (now.activeTabId === paper.id && now.studioView === null && now.studioTab === studioTab) setStudioView(saved.id);
    return saved;
  };

  const refine = async (instruction: string) =>
    artifact ? library.refine(artifact, instruction, lang) : Boolean(await promote(instruction));

  const pin = async (sectionKey: string) => {
    const target = artifact || (await promote());
    if (!target) return;
    const result = await library.guard(`pin:${target.id}`, async () => {
      const pinned = await api.pinArtifact(target.id, { section_id: sectionKey });
      await onBlocksChanged().catch(() => {});
      return pinned;
    });
    if (!result) return;
    library.upsert(result.artifact);
    const section = sections.find((s) => s.section_key === sectionKey);
    notify(t('studio.pinnedTo', { section: section?.title || '' }), 'success');
  };

  // Copilot commands can open a tab that is scrolled out of the strip.
  const tabsRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!inStudio) return;
    tabsRef.current?.querySelector('[aria-pressed="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [studioTab, studioView, inStudio]);

  const refining = library.busy.has(artifact ? artifact.id : presetKey);

  const canvas = shown && (
    <div ref={canvasRef} key={shown.key} className={`min-h-0 flex-1 ${refining || (loading && !artifact) ? 'opacity-60' : ''}`}>
      <ErrorBoundary
        resetKey={shown.data}
        fallback={<ErrorNotice className="mx-5 mt-8 max-w-2xl @2xl:mx-8" title={t('visual.failed')} />}
      >
        <ArtifactBody kind={shown.kind} data={shown.data} lang={lang} paper={paper} onJumpToPage={onJumpToPage} />
      </ErrorBoundary>
    </div>
  );

  return (
    <div className="@container flex h-full min-h-0 flex-col">
      <div className="flex h-10 shrink-0 items-center gap-1 border-b border-line px-3">
        <div
          ref={tabsRef}
          role="group"
          aria-label={t('reader.studio')}
          className="no-scrollbar flex min-w-0 flex-1 scroll-px-7 gap-0.5 overflow-x-auto overflow-y-hidden pr-7 [mask-image:linear-gradient(to_right,#000_calc(100%-28px),transparent)]"
        >
          {TABS.map((tab) => (
            <button
              key={tab}
              type="button"
              aria-pressed={studioView === null && studioTab === tab}
              onClick={() => setStudioTab(tab)}
              className={`${stripTab(studioView === null && studioTab === tab)} px-2.5`}
            >
              {t(`studio.${tab}`)}
            </button>
          ))}
          {(library.artifacts.length > 0 || library.jobs.length > 0) && (
            <span aria-hidden className="mx-1.5 h-4 w-px shrink-0 self-center bg-line-strong" />
          )}
          <ArtifactPills
            artifacts={library.artifacts}
            jobs={library.jobs}
            activeId={studioView}
            onSelect={setStudioView}
            onDelete={(target) =>
              void library.remove(target).then((done) => {
                if (done && useFoliaStore.getState().studioView === target.id) setStudioView(null);
              })
            }
          />
        </div>
        {!stub && <NewArtifactButton active={composing} onClick={() => setStudioView(NEW_ARTIFACT)} />}
        <Segmented<LanguageCode>
          label={t('reader.readingLanguage')}
          value={lang}
          onChange={onLangChange}
          options={[
            { id: 'en', label: 'EN' },
            { id: 'es', label: 'ES' },
          ]}
        />
        {artifact && (
          <VersionSwitcher
            artifact={artifact}
            disabled={refining}
            onSelect={(version) => void library.selectVersion(artifact, version)}
          />
        )}
        {shown && !stub && (
          <>
            <PinMenu sections={sections} pinned={Boolean(artifact?.pinned_block_id)} onPin={pin} />
            <ExportMenu kind={shown.kind} title={shown.title} data={shown.data} rootRef={canvasRef} />
          </>
        )}
        {studioView === null && entry?.data && (
          <IconButton label={t('reader.regenerate')} disabled={loading} onClick={() => void run(studioTab, true)}>
            <RefreshCw className={`size-3.5 ${loading ? 'animate-spin' : ''}`} />
          </IconButton>
        )}
      </div>

      {isLocalOutput(shown?.data.generated_by) && (
        <p className="shrink-0 border-b border-line px-5 py-2 text-[13px] text-ink-2">
          {t('studio.withoutAi')}{' '}
          <Button variant="link" onClick={() => setSettingsOpen(true)}>
            {t('reader.checkProviders')}
          </Button>
        </p>
      )}

      {stub ? (
        <EmptyState
          className="mx-auto w-full max-w-3xl px-5 pt-14 @2xl:px-8"
          title={t('studio.stubTitle')}
          actions={<AttachPdfButton paperId={paper.id} />}
        >
          {t('studio.stub')}
        </EmptyState>
      ) : (
        <>
          <div hidden={!composing} className="min-h-0 flex-1 overflow-y-auto">
            <ArtifactComposer
              key={composer.key}
              draft={composer.draft}
              sections={sections}
              figures={figures}
              activeSectionKey={activeSectionKey}
              onCreate={(request) => {
                setStudioView(create(request));
                openComposer(null);
              }}
            />
          </div>
          {studioView !== null && !composing && (
            <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
              {canvas ||
                (job ? (
                  <JobStatus
                    job={job}
                    onRetry={() => void library.retryJob(job)}
                    onEdit={() => {
                      openComposer(job.draft || null);
                      library.dismissJob(job.id);
                      setStudioView(NEW_ARTIFACT);
                    }}
                  />
                ) : library.loaded ? (
                  <EmptyState className="mx-auto w-full max-w-3xl px-5 @2xl:px-8" title={t('studio.missingTitle')}>
                    {t('studio.missingArtifact')}
                  </EmptyState>
                ) : (
                  <SkeletonLines lines={6} className="mx-auto w-full max-w-3xl px-5 pt-10 @2xl:px-8" />
                ))}
            </div>
          )}
          {studioView === null && (
            <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
              {studioTab === 'table_chart' && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void run('table_chart');
                  }}
                  className="mx-auto w-full max-w-5xl shrink-0 px-5 pb-1 pt-7 @2xl:px-8 @4xl:px-12"
                >
                  <Field label={t('studio.tablePlaceholder')} hint={t('studio.hint.table_chart')}>
                    {(props) => (
                      <textarea
                        {...props}
                        rows={3}
                        value={tableText}
                        onChange={(e) => setTableText(e.target.value)}
                        className={`${FIELD} field-sizing-content block !h-auto max-h-48 min-h-20 resize-none py-2 font-mono leading-relaxed`}
                      />
                    )}
                  </Field>
                  <Button type="submit" variant="primary" busy={loading} className="mt-3">
                    {tableText.trim() ? t('studio.plotThis') : t('studio.plotFromPaper')}
                  </Button>
                </form>
              )}
              {studioTab === 'micro_sim' && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    void run('micro_sim');
                  }}
                  className="mx-auto w-full max-w-6xl shrink-0 px-5 pb-1 pt-7 @2xl:px-8 @4xl:px-12"
                >
                  <Field label={t('studio.simPlaceholder')} hint={t('studio.hint.micro_sim')}>
                    {(props) => (
                      <div className="flex flex-wrap gap-2">
                        <input
                          {...props}
                          value={simTopic}
                          onChange={(e) => setSimTopic(e.target.value)}
                          className={`${FIELD} !w-auto flex-[1_1_14rem]`}
                        />
                        <Button type="submit" variant="primary" busy={loading}>
                          {t('studio.build')}
                        </Button>
                      </div>
                    )}
                  </Field>
                </form>
              )}

              {loading && (!entry?.data || ON_REQUEST.includes(studioTab)) ? (
                <div role="status" className="mx-auto w-full max-w-3xl px-5 pt-8 @2xl:px-8 @2xl:pt-10" aria-busy="true">
                  <p className="mb-6 text-sm text-ink-2">{t(`studio.loading.${studioTab}`)}</p>
                  <SkeletonLines lines={6} />
                </div>
              ) : entry?.status === 'error' ? (
                <div className="mx-auto w-full max-w-3xl px-5 pt-8 @2xl:px-8">
                  <ErrorNotice
                    title={t('visual.failed')}
                    message={entry.error || t('app.requestFailed')}
                    action={
                      <Button size="sm" variant="outline" onClick={() => void run(studioTab)}>
                        {t('app.retry')}
                      </Button>
                    }
                  />
                </div>
              ) : (
                canvas
              )}
            </div>
          )}
          {shown && (
            <RefineBar
              key={artifact?.id || presetKey}
              kind={shown.kind}
              data={shown.data}
              busy={refining}
              onRefine={refine}
            />
          )}
        </>
      )}
    </div>
  );
};
