import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { PanelLeft, PanelRight, Quote } from 'lucide-react';
import { api, shareInflight } from '../../services/api';
import { SKIM_LAYERS, isMetadataOnly, readerLanguage } from '../../services/paper';
import { WIDE_WIDTH, useFoliaStore } from '../../stores/useFoliaStore';
import type {
  Highlight,
  LanguageCode,
  LivingBlock,
  NotationEntry,
  Paper,
  PaperFigure,
  PaperReference,
  PaperSection,
  ReaderViewMode,
  SkimmingLayers,
  TokenBudgetMode,
} from '../../types/folia';
import { scrollMotion } from '../../services/platform';
import { PaperAlerts } from '../common/PaperAlerts';
import { Button, IconButton, ResizeHandle, Segmented, SkeletonLines } from '../common/ui';
import { CopilotPanel } from '../copilot/CopilotPanel';
import { Explorer } from './Explorer';
import { LivingPaperView } from './LivingPaperView';
import type { SkimMark } from './PdfPage';
import { PdfViewer } from './PdfViewer';

// React Flow, ELK and Recharts only load when the Studio is opened.
const VisualizationsStudio = lazy(() =>
  import('../copilot/VisualizationsStudio').then((m) => ({ default: m.VisualizationsStudio }))
);

const NO_GLOSSARY: NotationEntry[] = [];
const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));

function useWindowWidth(): number {
  const [width, setWidth] = useState(window.innerWidth);
  useEffect(() => {
    const onResize = () => setWidth(window.innerWidth);
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, []);
  return width;
}

export const ReaderWorkspace: React.FC<{ paper: Paper }> = ({ paper }) => {
  const { t } = useTranslation();
  const {
    viewMode,
    setViewMode,
    showExplorer,
    toggleExplorer,
    showCopilot,
    setShowCopilot,
    copilotWidth,
    setCopilotWidth,
    activePdfPage,
    jumpToPdfPage,
    setActiveSectionKey,
    setCitationPaper,
    settings,
    updatePaper,
    notify,
  } = useFoliaStore();
  const pdfVersion = useFoliaStore((s) => s.pdfVersions[paper.id] || 0);
  const allAlerts = useFoliaStore((s) => s.alerts);
  const alerts = useMemo(() => allAlerts.filter((a) => a.paper_id === paper.id), [allAlerts, paper.id]);
  const windowWidth = useWindowWidth();
  const lang = readerLanguage(paper, settings);
  const tokenBudgetMode = (settings.token_budget_mode as TokenBudgetMode) || 'balanced';

  const [sections, setSections] = useState<PaperSection[]>([]);
  const [blocks, setBlocks] = useState<LivingBlock[]>([]);
  const [ready, setReady] = useState(false);
  const [highlights, setHighlights] = useState<Highlight[]>([]);
  const [references, setReferences] = useState<PaperReference[]>([]);
  const [figures, setFigures] = useState<PaperFigure[]>([]);
  const [glossary, setGlossary] = useState<NotationEntry[] | null>(null);
  const [skimming, setSkimming] = useState<SkimmingLayers | null>(null);
  const [skimmingFailed, setSkimmingFailed] = useState(false);
  const [wantsSkimming, setWantsSkimming] = useState(false);
  const [enabledSkim, setEnabledSkim] = useState<Record<string, boolean>>({});

  const [splitRatio, setSplitRatio] = useState(() => Number(localStorage.getItem('folia_split')) || 0.5);
  const stageRef = useRef<HTMLElement>(null);

  // Panes mount on first visit, then stay mounted so scroll position and drafts survive a mode switch.
  const showsPdf = viewMode === 'pdf' || viewMode === 'split';
  const showsLiving = viewMode === 'living' || viewMode === 'split';
  const [visited, setVisited] = useState({
    pdf: showsPdf,
    living: showsLiving,
    studio: viewMode === 'studio',
    explorer: showExplorer,
  });
  useEffect(() => {
    setVisited((v) => ({
      pdf: v.pdf || showsPdf,
      living: v.living || showsLiving,
      studio: v.studio || viewMode === 'studio',
      explorer: v.explorer || showExplorer,
    }));
  }, [showsPdf, showsLiving, viewMode, showExplorer]);

  // Symbol definitions only show in the PDF and the Explorer, so they wait until one of them has been opened.
  const needsGlossary = tokenBudgetMode === 'auto' || visited.pdf || visited.explorer;

  const reloadBlocks = useCallback(async () => {
    setBlocks(await api.listBlocks(paper.id));
  }, [paper.id]);

  useEffect(() => {
    let live = true;
    setReady(false);
    Promise.all([api.listSections(paper.id), api.listBlocks(paper.id), api.listHighlights(paper.id)])
      .then(([secs, blks, hls]) => {
        if (!live) return;
        setSections([...secs].sort((a, b) => a.order_index - b.order_index));
        setBlocks(blks);
        setHighlights(hls);
        setReady(true);
      })
      .catch((err) => live && notify(err?.message || t('app.requestFailed'), 'error'));
    api
      .listReferences(paper.id)
      .then((res) => live && setReferences(res.references || []))
      .catch(() => live && setReferences([]));
    return () => {
      live = false;
    };
  }, [paper.id, pdfVersion, notify, t]);

  useEffect(() => {
    if (isMetadataOnly(paper)) {
      setGlossary([]);
      return;
    }
    if (!needsGlossary) return;
    let live = true;
    setGlossary(null);
    shareInflight(`glossary|${paper.id}|${lang}|${pdfVersion}`, () =>
      api.notationGlossary(paper.id, { language: lang })
    )
      .then((res) => live && setGlossary(res.entries || []))
      .catch(() => live && setGlossary([]));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paper.id, lang, pdfVersion, needsGlossary]);

  useEffect(() => {
    if (isMetadataOnly(paper)) {
      setFigures([]);
      return;
    }
    let live = true;
    shareInflight(`figures|${paper.id}|${lang}|${pdfVersion}`, () => api.listFigures(paper.id, lang))
      .then((res) => live && setFigures(res.figures || []))
      .catch(() => live && setFigures([]));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [paper.id, lang, pdfVersion]);

  useEffect(() => {
    if (!wantsSkimming) return;
    let live = true;
    setSkimming(null);
    setSkimmingFailed(false);
    shareInflight(`skim|${paper.id}|${lang}|${pdfVersion}`, () => api.skimmingLayers(paper.id, { language: lang }))
      .then((res) => live && setSkimming(res))
      .catch(() => live && setSkimmingFailed(true));
    return () => {
      live = false;
    };
  }, [wantsSkimming, paper.id, lang, pdfVersion]);

  // Whatever page is in view decides what "current section" means, unless the Living Paper says otherwise.
  useEffect(() => {
    const current = [...sections].reverse().find((s) => s.page_start <= activePdfPage) || sections[0];
    if (current) setActiveSectionKey(current.section_key);
  }, [activePdfPage, sections, setActiveSectionKey]);

  const skims = useMemo<SkimMark[]>(
    () =>
      SKIM_LAYERS.filter(({ key }) => enabledSkim[key]).flatMap(({ key, color }) =>
        (skimming?.[key] || []).map((item) => ({
          color,
          label: t(`reader.skimmingTypes.${key}`),
          text: item.text,
          page: item.page_number,
        }))
      ),
    [enabledSkim, skimming, t]
  );

  const setLanguage = useCallback(
    (code: LanguageCode) => void updatePaper(paper.id, { ai_language_override: code }),
    [paper.id, updatePaper]
  );

  const selectSection = (sec: PaperSection) => {
    if (viewMode !== 'living') jumpToPdfPage(sec.page_start);
    setActiveSectionKey(sec.section_key);
    document.getElementById(`living-${sec.section_key}`)?.scrollIntoView({ behavior: scrollMotion(), block: 'start' });
  };

  const deleteHighlight = async (id: string) => {
    try {
      await api.deleteHighlight(id);
      setHighlights((prev) => prev.filter((h) => h.id !== id));
    } catch {
      notify(t('app.requestFailed'), 'error');
    }
  };

  const floatExplorer = windowWidth < WIDE_WIDTH && viewMode === 'split';
  const floatCopilot = windowWidth < 900;
  const maxCopilot = Math.max(300, Math.min(600, windowWidth - 560));

  return (
    <div className="@container flex min-h-0 flex-1 flex-col">
      <div role="group" aria-label={t('reader.toolbar')} className="grid h-[42px] shrink-0 grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-3 border-b border-line px-2">
        <div className="flex min-w-0 items-center gap-1.5">
          <IconButton
            label={t('reader.toggleExplorer')}
            shortcut="Ctrl+B"
            active={showExplorer}
            onClick={toggleExplorer}
          >
            <PanelLeft className="size-4" />
          </IconButton>
          <h1 className="truncate text-[13px] text-ink-2" data-tip={paper.title}>
            {paper.title}
          </h1>
        </div>

        <Segmented<ReaderViewMode>
          label={t('reader.stage')}
          value={viewMode}
          onChange={setViewMode}
          options={[
            { id: 'pdf', label: t('reader.pdf') },
            { id: 'living', label: t('reader.livingPaper') },
            { id: 'split', label: t('reader.split') },
            { id: 'studio', label: t('reader.studio') },
          ]}
        />

        <div className="flex items-center justify-end gap-1">
          <Button size="sm" icon={<Quote className="size-3.5" />} onClick={() => setCitationPaper(paper)}>
            <span className="sr-only @3xl:not-sr-only">{t('library.cite')}</span>
          </Button>
          <IconButton
            label={t('reader.toggleCopilot')}
            shortcut="Ctrl+L"
            active={showCopilot}
            onClick={() => setShowCopilot(!showCopilot)}
          >
            <PanelRight className="size-4" />
          </IconButton>
        </div>
      </div>

      <PaperAlerts
        alerts={alerts}
        className="max-h-[40%] shrink-0 overflow-y-auto rounded-none border-b border-line"
      />

      <div className="relative flex min-h-0 flex-1 overflow-hidden">
        {showExplorer && (
          <aside
            aria-label={t('reader.explorer')}
            className={`w-[244px] shrink-0 border-r border-line bg-rail ${
              floatExplorer ? 'fade-in absolute inset-y-0 left-0 z-panel shadow-float' : ''
            }`}
          >
            <Explorer
              sections={sections}
              highlights={highlights}
              glossary={glossary}
              skimming={skimming}
              skimmingFailed={skimmingFailed}
              enabledSkim={enabledSkim}
              onNeedSkimming={() => setWantsSkimming(true)}
              onToggleSkim={(key) => setEnabledSkim((p) => ({ ...p, [key]: !p[key] }))}
              onSelectSection={selectSection}
              onDeleteHighlight={(id) => void deleteHighlight(id)}
            />
          </aside>
        )}

        <main ref={stageRef} className="flex min-w-0 flex-1">
          {(visited.pdf || showsPdf) && (
            <div
              hidden={!showsPdf}
              className="h-full min-w-0 shrink-0"
              style={{ width: viewMode === 'split' ? `${splitRatio * 100}%` : '100%' }}
            >
              <PdfViewer
                paper={paper}
                hidden={!showsPdf}
                highlights={highlights}
                glossary={glossary || NO_GLOSSARY}
                references={references}
                skims={skims}
                onHighlightsChange={setHighlights}
              />
            </div>
          )}
          {viewMode === 'split' && (
            <ResizeHandle
              label={t('reader.resizeSplit')}
              value={((splitRatio - 0.28) / 0.44) * 100}
              onDrag={(dx) => {
                const total = stageRef.current?.clientWidth || 1;
                setSplitRatio((r) => clamp(r + dx / total, 0.28, 0.72));
              }}
              onEnd={() => localStorage.setItem('folia_split', String(splitRatio))}
            />
          )}
          {(visited.living || showsLiving) && (
            <div hidden={!showsLiving} className="h-full min-w-0 flex-1">
              <LivingPaperView
                paper={paper}
                sections={sections}
                blocks={blocks}
                references={references}
                figures={figures}
                ready={ready}
                lang={lang}
                onLangChange={setLanguage}
                onBlocksChanged={reloadBlocks}
                onJumpToPage={jumpToPdfPage}
              />
            </div>
          )}
          {(visited.studio || viewMode === 'studio') && (
            <div hidden={viewMode !== 'studio'} className="h-full min-w-0 flex-1">
              <Suspense
                fallback={
                  <div className="mx-auto max-w-3xl px-8 pt-10">
                    <SkeletonLines lines={6} />
                  </div>
                }
              >
                <VisualizationsStudio
                  paper={paper}
                  sections={sections}
                  figures={figures}
                  lang={lang}
                  onLangChange={setLanguage}
                  onBlocksChanged={reloadBlocks}
                  onJumpToPage={jumpToPdfPage}
                />
              </Suspense>
            </div>
          )}
        </main>

        {showCopilot && !floatCopilot && (
          <ResizeHandle
            label={t('reader.resizeCopilot')}
            value={((Math.min(copilotWidth, maxCopilot) - 300) / Math.max(1, maxCopilot - 300)) * 100}
            onDrag={(dx) =>
              setCopilotWidth(clamp(useFoliaStore.getState().copilotWidth - dx, 300, maxCopilot))
            }
          />
        )}
        <aside
          aria-label="Copilot"
          hidden={!showCopilot}
          style={{ width: Math.min(copilotWidth, maxCopilot) }}
          className={`shrink-0 bg-rail ${floatCopilot ? 'fade-in absolute inset-y-0 right-0 z-panel max-w-full shadow-float' : ''}`}
        >
          <CopilotPanel
            paper={paper}
            sections={sections}
            blocks={blocks}
            lang={lang}
            onBlocksChanged={reloadBlocks}
            onJumpToPage={jumpToPdfPage}
          />
        </aside>
      </div>
    </div>
  );
};
