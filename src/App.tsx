import React, { Suspense, lazy, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertCircle, Bot, Check, Compass, FileDown, Moon, Search, Settings, Sun, X } from 'lucide-react';
import { FoliaMark } from './components/common/FoliaMark';
import { CitationModal } from './components/common/CitationModal';
import { CommandPalette } from './components/common/CommandPalette';
import { SettingsModal } from './components/common/SettingsModal';
import { SotaMatrixModal } from './components/common/SotaMatrixModal';
import { ErrorBoundary } from './components/common/ErrorBoundary';
import { Button, IconButton, Spinner } from './components/common/ui';
import { LibraryView } from './components/library/LibraryView';
import { useFoliaStore } from './stores/useFoliaStore';
import { budgetTone, formatCost, formatTokens } from './services/usage';

// PDF.js and the reader are fetched right after the library paints, before the first paper is opened.
const loadReader = () => import('./components/reader/ReaderWorkspace');
const ReaderWorkspace = lazy(() => loadReader().then((m) => ({ default: m.ReaderWorkspace })));

// The cross-paper Studio brings the diagram and chart libraries, so it only loads when opened.
const MultiPaperStudioModal = lazy(() =>
  import('./components/library/MultiPaperStudioModal').then((m) => ({ default: m.MultiPaperStudioModal }))
);

// Discover loads on first visit and stays mounted so results, filters and snowballing history persist.
const DiscoverView = lazy(() =>
  import('./components/discover/DiscoverView').then((m) => ({ default: m.DiscoverView }))
);

// Agent Hub loads lazily so the main bundle stays compact.
const AgentHubView = lazy(() =>
  import('./components/agents/AgentHubView').then((m) => ({ default: m.AgentHubView }))
);

/** Tokens and cost of the last 30 days. Opens the full breakdown. */
const UsagePill: React.FC = () => {
  const { t, i18n } = useTranslation();
  const badge = useFoliaStore((s) => s.usageBadge);
  const setSettingsOpen = useFoliaStore((s) => s.setSettingsOpen);
  if (!badge || badge.calls <= 0) return null;
  const tokens = formatTokens(badge.tokens, i18n.language);
  const cost = formatCost(badge.cost, i18n.language, true);
  const label = t('app.usageBadge', { tokens, cost });
  const tone = badge.budget > 0 ? budgetTone(badge.cost / badge.budget) : 'normal';
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      onClick={() => setSettingsOpen(true, 'usage')}
      className={`hidden h-7 items-center whitespace-nowrap rounded-md px-1.5 text-xs tabular-nums transition-colors hover:bg-hover sm:flex ${
        tone === 'normal' ? 'text-ink-3 hover:text-ink' : 'text-warn'
      }`}
    >
      {tokens} · {cost}
    </button>
  );
};

const TabBar: React.FC = () => {
  const { t } = useTranslation();
  const {
    openTabs,
    activeTabId,
    homeView,
    pendingAgentReviews,
    allPapersById,
    setActiveTab,
    setHomeView,
    openDiscover,
    openAgents,
    closePaperTab,
    isDark,
    setTheme,
    uiLanguage,
    setUiLanguage,
    setCommandPaletteOpen,
    setSettingsOpen,
  } = useFoliaStore();
  const tabsRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    tabsRef.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [activeTabId, openTabs.length]);

  const tabClass = (active: boolean) =>
    `relative flex h-full items-center text-[13px] transition-colors ${
      active
        ? 'bg-canvas text-ink'
        : 'text-ink-2 hover:text-ink'
    }`;

  return (
    // The rule under the bar is an inset shadow, so the active tab paints over it without overflowing the strip.
    <header className="flex h-[42px] shrink-0 select-none items-stretch overflow-hidden bg-rail shadow-[inset_0_-1px_0_var(--line)]">
      <div className="flex w-11 shrink-0 items-center justify-center" title="Folia">
        <FoliaMark className="size-[22px]" />
      </div>

      <div ref={tabsRef} role="tablist" className="no-scrollbar flex min-w-0 flex-1 overflow-x-auto overflow-y-hidden">
        <button
          type="button"
          role="tab"
          aria-selected={activeTabId === null && homeView === 'library'}
          onClick={() => {
            setHomeView('library');
            setActiveTab(null);
          }}
          className={`${tabClass(activeTabId === null && homeView === 'library')} shrink-0 border-x border-line px-4 font-medium`}
        >
          {t('app.library')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTabId === null && homeView === 'discover'}
          onClick={() => openDiscover()}
          className={`${tabClass(activeTabId === null && homeView === 'discover')} shrink-0 gap-1.5 border-r border-line px-3.5 font-medium`}
        >
          <Compass className="size-3.5" />
          {t('app.discover')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTabId === null && homeView === 'agents'}
          onClick={() => openAgents()}
          className={`${tabClass(activeTabId === null && homeView === 'agents')} shrink-0 gap-1.5 border-r border-line px-3.5 font-medium`}
        >
          <Bot className="size-3.5" />
          {t('app.agents')}
          {pendingAgentReviews > 0 && (
            <span className="ml-0.5 rounded-full bg-accent-solid px-1.5 text-[10px] font-semibold leading-4 text-white tabular-nums">
              {pendingAgentReviews}
            </span>
          )}
        </button>
        {openTabs.map((id) => {
          const paper = allPapersById[id];
          if (!paper) return null;
          const active = activeTabId === id;
          return (
            <div
              key={id}
              className={`${tabClass(active)} group min-w-28 max-w-60 flex-[0_1_240px] border-r border-line`}
              onAuxClick={(e) => {
                if (e.button === 1) closePaperTab(id);
              }}
            >
              <button
                type="button"
                role="tab"
                aria-selected={active}
                title={paper.title}
                onClick={() => setActiveTab(id)}
                className="h-full min-w-0 flex-1 truncate pl-3.5 pr-1 text-left"
              >
                {paper.title}
              </button>
              <button
                type="button"
                aria-label={t('app.closeTab', { title: paper.title })}
                onClick={() => closePaperTab(id)}
                className={`mr-2 rounded p-0.5 text-ink-3 hover:bg-hover hover:text-ink focus-visible:opacity-100 group-hover:opacity-100 ${active ? '' : 'opacity-0'}`}
              >
                <X className="size-3.5" />
              </button>
            </div>
          );
        })}
      </div>

      <div className="flex shrink-0 items-center gap-0.5 px-2">
        <button
          type="button"
          onClick={() => setCommandPaletteOpen(true)}
          aria-label={t('app.commandPalette')}
          className="mr-1 flex h-7 items-center gap-2 rounded-md px-2 text-xs text-ink-3 transition-colors hover:bg-hover hover:text-ink"
        >
          <Search className="size-3.5" />
          <kbd className="font-sans">Ctrl K</kbd>
        </button>
        <button
          type="button"
          onClick={() => setUiLanguage(uiLanguage === 'en' ? 'es' : 'en')}
          title={t('settings.uiLanguage')}
          aria-label={`${t('settings.uiLanguage')}: ${uiLanguage.toUpperCase()}`}
          className="h-7 rounded-md px-1.5 text-xs font-medium text-ink-3 hover:bg-hover"
        >
          <span className={uiLanguage === 'en' ? 'text-ink' : ''}>EN</span>
          <span className="mx-0.5 opacity-50">/</span>
          <span className={uiLanguage === 'es' ? 'text-ink' : ''}>ES</span>
        </button>
        <IconButton
          label={isDark ? t('palette.toLight') : t('palette.toDark')}
          onClick={() => setTheme(isDark ? 'light' : 'dark')}
        >
          {isDark ? <Sun className="size-4" /> : <Moon className="size-4" />}
        </IconButton>
        <UsagePill />
        <IconButton label={t('app.settings')} onClick={() => setSettingsOpen(true)}>
          <Settings className="size-4" />
        </IconButton>
      </div>
    </header>
  );
};

/** PDFs can be dropped anywhere in the window, in the library or while reading. */
const WindowDropzone: React.FC = () => {
  const { t } = useTranslation();
  const [dragging, setDragging] = useState(false);
  const projectName = useFoliaStore((s) => s.projects.find((p) => p.id === s.activeProjectId)?.name);

  useEffect(() => {
    let depth = 0;
    const hasFiles = (e: DragEvent) => Boolean(e.dataTransfer?.types.includes('Files'));
    const onEnter = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      depth += 1;
      setDragging(true);
    };
    const onOver = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'copy';
    };
    const onLeave = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      depth = Math.max(0, depth - 1);
      if (depth === 0) setDragging(false);
    };
    const onDrop = (e: DragEvent) => {
      if (!hasFiles(e)) return;
      e.preventDefault();
      depth = 0;
      setDragging(false);
      if (e.dataTransfer?.files.length) void useFoliaStore.getState().uploadPapers(e.dataTransfer.files);
    };
    window.addEventListener('dragenter', onEnter);
    window.addEventListener('dragover', onOver);
    window.addEventListener('dragleave', onLeave);
    window.addEventListener('drop', onDrop);
    return () => {
      window.removeEventListener('dragenter', onEnter);
      window.removeEventListener('dragover', onOver);
      window.removeEventListener('dragleave', onLeave);
      window.removeEventListener('drop', onDrop);
    };
  }, []);

  if (!dragging) return null;
  return (
    <div className="pointer-events-none fixed inset-0 z-[60] flex items-center justify-center bg-canvas/85">
      <div className="absolute inset-3 rounded-xl border-2 border-dashed border-accent/60" />
      <div className="fade-up flex flex-col items-center gap-3 text-center">
        <FileDown className="size-8 text-accent" strokeWidth={1.6} />
        <p className="text-lg font-medium">
          {projectName ? t('app.dropInto', { project: projectName }) : t('library.noProject')}
        </p>
      </div>
    </div>
  );
};

/** Import queue and toasts share one corner, clear of the Copilot composer. */
const Notifications: React.FC = () => {
  const { t } = useTranslation();
  const { uploadingFiles, dismissUpload, toasts, activeTabId, showCopilot, copilotWidth, viewMode } = useFoliaStore();
  if (!uploadingFiles.length && !toasts.length) return null;
  const right = activeTabId && showCopilot ? copilotWidth + 16 : 16;
  // The Studio keeps its refine bar along the bottom edge.
  const bottom = activeTabId && viewMode === 'studio' ? 60 : 16;

  return (
    <div
      aria-live="polite"
      style={{ right, bottom }}
      className="pointer-events-none fixed z-[55] flex w-80 max-w-[calc(100vw-32px)] flex-col items-end gap-2"
    >
      {uploadingFiles.length > 0 && (
        <div className="fade-up pointer-events-auto w-full divide-y divide-line rounded-lg border border-line bg-elevated shadow-float">
          {uploadingFiles.map((u) => (
            <div key={u.id} className="flex items-start gap-2.5 px-3 py-2.5 text-[13px]">
              <span className="mt-0.5 shrink-0">
                {u.status === 'uploading' && <Spinner className="size-3.5 text-accent" />}
                {u.status === 'done' && <Check className="size-3.5 text-ok" />}
                {u.status === 'error' && <AlertCircle className="size-3.5 text-bad" />}
              </span>
              <div className="min-w-0 flex-1">
                <div className="truncate">{u.name}</div>
                <div className={`text-xs ${u.status === 'error' ? 'line-clamp-3 text-bad' : 'text-ink-3'}`}>
                  {u.status === 'uploading' && t('library.importing')}
                  {u.status === 'done' && t('library.imported')}
                  {u.status === 'error' && u.error}
                </div>
              </div>
              {u.status !== 'uploading' && (
                <IconButton label={t('app.close')} className="-mr-1 -mt-0.5 size-6" onClick={() => dismissUpload(u.id)}>
                  <X className="size-3.5" />
                </IconButton>
              )}
            </div>
          ))}
        </div>
      )}
      {toasts.map((toast) => (
        <div
          key={toast.id}
          className="fade-up pointer-events-auto flex items-center gap-2 rounded-lg border border-line bg-elevated px-3 py-2 text-[13px] shadow-float"
        >
          {toast.tone === 'error' && <AlertCircle className="size-3.5 shrink-0 text-bad" />}
          {toast.tone === 'success' && <Check className="size-3.5 shrink-0 text-ok" />}
          {toast.message}
        </div>
      ))}
    </div>
  );
};

export const App: React.FC = () => {
  const { t } = useTranslation();
  const backendOnline = useFoliaStore((s) => s.backendOnline);
  const loading = useFoliaStore((s) => s.loading);
  const multiPaperStudioOpen = useFoliaStore((s) => s.multiPaperStudioOpen);
  const homeView = useFoliaStore((s) => s.homeView);
  const discoverVisited = useFoliaStore((s) => s.discoverVisited);
  const agentsVisited = useFoliaStore((s) => s.agentsVisited);
  const bootstrap = useFoliaStore((s) => s.bootstrap);
  const activePaper = useFoliaStore((s) => (s.activeTabId ? s.allPapersById[s.activeTabId] : null) || null);
  const showDiscover = !activePaper && homeView === 'discover';
  const showAgents = !activePaper && homeView === 'agents';
  const showLibrary = !activePaper && homeView === 'library';

  useEffect(() => {
    void bootstrap();
    void loadReader().catch(() => {}); // a failed preload is retried when a paper opens
  }, [bootstrap]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return;
      const s = useFoliaStore.getState();
      const key = e.key.toLowerCase();
      if (key === 'k') {
        e.preventDefault();
        s.setCommandPaletteOpen(!s.commandPaletteOpen);
      } else if (key === 'l' && s.activeTabId) {
        e.preventDefault();
        s.setShowCopilot(!s.showCopilot);
      } else if (key === 'b' && s.activeTabId) {
        e.preventDefault();
        s.toggleExplorer();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  return (
    <div className="flex h-screen w-screen flex-col overflow-hidden bg-canvas text-ink">
      <TabBar />
      {!backendOnline && (
        <div className="flex shrink-0 items-center gap-3 border-b border-line px-4 py-1.5 text-[13px]">
          <AlertCircle className="size-4 shrink-0 text-warn" />
          <span className="min-w-0 flex-1">{t('app.backendOffline')}</span>
          <Button className="h-7" busy={loading} onClick={() => void bootstrap()}>
            {t('app.retry')}
          </Button>
        </div>
      )}
      {activePaper && (
        <Suspense
          fallback={
            <div className="flex min-h-0 flex-1 items-center justify-center">
              <Spinner className="size-5" />
            </div>
          }
        >
          <ReaderWorkspace key={activePaper.id} paper={activePaper} />
        </Suspense>
      )}
      {showLibrary && <LibraryView />}
      {discoverVisited && (
        <div className={showDiscover ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}>
          <ErrorBoundary
            fallback={
              <div className="flex min-h-0 flex-1 items-center justify-center p-8 text-sm text-ink-2">
                {t('discover.loadFailed')}
              </div>
            }
          >
            <Suspense
              fallback={
                <div className="flex min-h-0 flex-1 items-center justify-center">
                  <Spinner className="size-5" />
                </div>
              }
            >
              <DiscoverView />
            </Suspense>
          </ErrorBoundary>
        </div>
      )}
      {agentsVisited && (
        <div className={showAgents ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}>
          <ErrorBoundary
            fallback={
              <div className="flex min-h-0 flex-1 items-center justify-center p-8 text-sm text-ink-2">
                {t('agents.loadFailed')}
              </div>
            }
          >
            <Suspense
              fallback={
                <div className="flex min-h-0 flex-1 items-center justify-center">
                  <Spinner className="size-5" />
                </div>
              }
            >
              <AgentHubView />
            </Suspense>
          </ErrorBoundary>
        </div>
      )}
      <WindowDropzone />
      <Notifications />
      <CommandPalette />
      <SettingsModal />
      <CitationModal />
      <SotaMatrixModal />
      {multiPaperStudioOpen && (
        <ErrorBoundary fallback={null}>
          <Suspense fallback={null}>
            <MultiPaperStudioModal />
          </Suspense>
        </ErrorBoundary>
      )}
    </div>
  );
};

export default App;
