import React, { Suspense, lazy, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertCircle, Bot, Check, Compass, FileDown, Library, Loader2, Moon, Search, Settings, Sun, X } from 'lucide-react';
import { CommandPalette } from './components/common/CommandPalette';
import { ErrorBoundary } from './components/common/ErrorBoundary';
import { FoliaMark } from './components/common/FoliaMark';
import { ReadingContextReporter } from './components/common/ReadingContextReporter';
import { Tooltips } from './components/common/Tooltips';
import { Button, ErrorNotice, IconButton, Kbd, SkeletonLines, Spinner, ViewSkeleton } from './components/common/ui';
import { LibraryView } from './components/library/LibraryView';
import { useFoliaStore } from './stores/useFoliaStore';
import { focusVisible, isDesktopApp } from './services/platform';
import { budgetTone, formatCost, formatTokens } from './services/usage';

// PDF.js and the reader are fetched right after the library paints, before the first paper is opened.
const loadReader = () => import('./components/reader/ReaderWorkspace');
const ReaderWorkspace = lazy(() => loadReader().then((m) => ({ default: m.ReaderWorkspace })));

// Dialogs are fetched right after the first paint, so they stay out of the initial load and still open at once.
const loadSettings = () => import('./components/common/SettingsModal');
const loadCitations = () => import('./components/common/CitationModal');
const loadMatrix = () => import('./components/common/SotaMatrixModal');
const SettingsModal = lazy(() => loadSettings().then((m) => ({ default: m.SettingsModal })));
const CitationModal = lazy(() => loadCitations().then((m) => ({ default: m.CitationModal })));
const SotaMatrixModal = lazy(() => loadMatrix().then((m) => ({ default: m.SotaMatrixModal })));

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
      data-tip={label}
      onClick={() => setSettingsOpen(true, 'usage')}
      className={`fade-in hidden h-7 items-center gap-2 whitespace-nowrap rounded-md px-2 text-xs tabular-nums transition-colors hover:bg-hover lg:flex ${
        tone === 'normal' ? 'text-ink-3 hover:text-ink' : 'text-warn'
      }`}
    >
      <span className="sr-only">{label}</span>
      <span aria-hidden>{tokens}</span>
      <span aria-hidden className="h-3 w-px bg-line-strong" />
      <span aria-hidden>{cost}</span>
    </button>
  );
};

/** One of the three places of the app. Its shortcut is Alt and its position. */
const ViewLink: React.FC<{
  active: boolean;
  shortcut: string;
  icon: React.ReactNode;
  label: string;
  badge?: { count: number; label: string };
  onClick: () => void;
}> = ({ active, shortcut, icon, label, badge, onClick }) => (
  <button
    type="button"
    aria-current={active ? 'page' : undefined}
    aria-keyshortcuts={shortcut}
    data-tip={label}
    data-tip-keys={shortcut}
    onClick={onClick}
    className={`flex h-full shrink-0 items-center gap-1.5 border-r border-line px-3.5 text-[13px] font-medium transition-colors ${
      active ? 'bg-canvas text-ink' : 'text-ink-2 hover:bg-hover hover:text-ink'
    }`}
  >
    <span className={active ? 'text-accent' : ''}>{icon}</span>
    <span className="hidden sm:inline">{label}</span>
    <span className="sr-only sm:hidden">{label}</span>
    {badge && badge.count > 0 && (
      <span className="ml-0.5 rounded-full bg-accent-solid px-1.5 text-[11px] font-semibold leading-4 text-white tabular-nums">
        {badge.count}
        <span className="sr-only"> {badge.label}</span>
      </span>
    )}
  </button>
);

const TopBar: React.FC = () => {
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
  const tabsRef = useRef<HTMLUListElement>(null);

  useEffect(() => {
    tabsRef.current?.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [activeTabId, openTabs.length]);

  const papers = openTabs.map((id) => allPapersById[id]).filter(Boolean);

  return (
    // The rule under the bar is an inset shadow, so the active tab paints over it without overflowing the strip.
    <header className="flex h-[42px] shrink-0 select-none items-stretch bg-rail shadow-[inset_0_-1px_0_var(--line)]">
      <div className="flex w-11 shrink-0 items-center justify-center border-r border-line">
        <FoliaMark className="size-[22px]" />
        <span className="sr-only">Folia</span>
      </div>

      <nav aria-label={t('app.views')} className="flex shrink-0">
        <ViewLink
          active={!activeTabId && homeView === 'library'}
          shortcut="Alt+1"
          icon={<Library className="size-3.5" />}
          label={t('app.library')}
          onClick={() => {
            setHomeView('library');
            setActiveTab(null);
          }}
        />
        <ViewLink
          active={!activeTabId && homeView === 'discover'}
          shortcut="Alt+2"
          icon={<Compass className="size-3.5" />}
          label={t('app.discover')}
          onClick={() => openDiscover()}
        />
        <ViewLink
          active={!activeTabId && homeView === 'agents'}
          shortcut="Alt+3"
          icon={<Bot className="size-3.5" />}
          label={t('app.agents')}
          badge={{ count: pendingAgentReviews, label: t('app.pendingReviews') }}
          onClick={() => openAgents()}
        />
      </nav>

      <nav aria-label={t('app.openPapers')} className="flex min-w-0 flex-1">
        <ul ref={tabsRef} className="no-scrollbar flex min-w-0 flex-1 overflow-x-auto overflow-y-hidden">
          {papers.map((paper) => {
            const active = activeTabId === paper.id;
            return (
              <li
                key={paper.id}
                className={`group flex h-full min-w-32 max-w-60 flex-[0_1_240px] items-center border-r border-line text-[13px] transition-colors ${
                  active ? 'bg-canvas text-ink' : 'text-ink-2 hover:bg-hover hover:text-ink'
                }`}
                onAuxClick={(e) => {
                  if (e.button === 1) closePaperTab(paper.id);
                }}
              >
                <button
                  type="button"
                  aria-current={active ? 'page' : undefined}
                  data-tip={paper.title}
                  onClick={() => setActiveTab(paper.id)}
                  className="h-full min-w-0 flex-1 truncate pl-3.5 pr-1 text-left focus-visible:-outline-offset-2"
                >
                  {paper.title}
                </button>
                <button
                  type="button"
                  aria-label={t('app.closeTab', { title: paper.title })}
                  onClick={() => closePaperTab(paper.id)}
                  className={`mr-1.5 flex size-6 shrink-0 items-center justify-center rounded-md text-ink-3 hover:bg-hover hover:text-ink ${active ? '' : 'reveal'}`}
                >
                  <X className="size-3.5" />
                </button>
              </li>
            );
          })}
        </ul>
      </nav>

      <div className="flex shrink-0 items-center gap-0.5 px-2">
        <UsagePill />
        <button
          type="button"
          onClick={() => setCommandPaletteOpen(true)}
          aria-keyshortcuts="Control+K"
          data-tip={t('app.commandPalette')}
          data-tip-keys="Ctrl+K"
          className="mx-1 flex h-7 items-center gap-2 rounded-md border border-line-strong bg-elevated pl-2 pr-1.5 text-xs text-ink-2 transition-colors hover:border-line-control hover:text-ink"
        >
          <Search className="size-3.5" />
          <span className="hidden md:inline">{t('app.search')}</span>
          <span className="sr-only md:hidden">{t('app.search')}</span>
          <Kbd className="ml-1 hidden border-line bg-transparent md:inline-flex">Ctrl K</Kbd>
        </button>
        <button
          type="button"
          onClick={() => setUiLanguage(uiLanguage === 'en' ? 'es' : 'en')}
          data-tip={t('settings.uiLanguage')}
          className="hidden h-7 rounded-md px-1.5 text-xs font-medium text-ink-3 transition-colors hover:bg-hover sm:block"
        >
          <span className="sr-only">{t('settings.uiLanguage')}: </span>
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
        <IconButton label={t('app.settings')} shortcut="Ctrl+," onClick={() => setSettingsOpen(true)}>
          <Settings className="size-4" />
        </IconButton>
      </div>
    </header>
  );
};

/** The reader's toolbar and panes, while PDF.js loads. */
const ReaderSkeleton: React.FC<{ title: string }> = ({ title }) => (
  <main aria-busy className="flex min-h-0 flex-1 flex-col">
    <h1 className="flex h-[42px] shrink-0 items-center truncate border-b border-line px-4 text-[13px] text-ink-2">{title}</h1>
    <div className="flex min-h-0 flex-1" aria-hidden>
      <div className="flex flex-1 justify-center overflow-hidden bg-[var(--pdf-desk)] p-6">
        <div className="h-[130%] w-full max-w-2xl bg-elevated p-12">
          <SkeletonLines lines={14} />
        </div>
      </div>
      <div className="hidden flex-1 overflow-hidden p-10 lg:block">
        <SkeletonLines lines={12} />
      </div>
    </div>
  </main>
);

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
    <div className="pointer-events-none fixed inset-0 z-drop flex items-center justify-center bg-canvas/85">
      <div className="absolute inset-3 rounded-xl border-2 border-dashed border-accent" />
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
  const { uploadingFiles, dismissUpload, toasts, dismissToast, activeTabId, showCopilot, copilotWidth, viewMode } = useFoliaStore();
  const right = activeTabId && showCopilot ? copilotWidth + 16 : 16;
  // The Studio keeps its refine bar along the bottom edge.
  const bottom = activeTabId && viewMode === 'studio' ? 60 : 16;

  return (
    // Always mounted: a live region has to exist before the text it announces.
    <div
      aria-live="polite"
      style={{ right, bottom }}
      className="pointer-events-none fixed z-toast flex w-80 max-w-[calc(100vw-32px)] flex-col items-end gap-2"
    >
      {uploadingFiles.length > 0 && (
        <div className="fade-up pointer-events-auto w-full divide-y divide-line rounded-lg bg-elevated shadow-float">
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
          className="fade-up pointer-events-auto flex items-start gap-2 rounded-lg bg-elevated px-3 py-2 text-[13px] leading-5 shadow-float"
        >
          {toast.tone === 'error' && <AlertCircle className="mt-[3px] size-3.5 shrink-0 text-bad" />}
          {toast.tone === 'success' && <Check className="mt-[3px] size-3.5 shrink-0 text-ok" />}
          <span className="min-w-0 break-words">{toast.message}</span>
          {toast.tone === 'error' && (
            <IconButton label={t('app.close')} className="-my-0.5 -mr-1.5 size-6" onClick={() => dismissToast(toast.id)}>
              <X className="size-3.5" />
            </IconButton>
          )}
        </div>
      ))}
    </div>
  );
};

/** Each dialog mounts on opening and has its own boundary, so one that fails leaves the window working. */
const Dialogs: React.FC = () => {
  const settings = useFoliaStore((s) => s.settingsOpen);
  const citations = useFoliaStore((s) => s.citationPaper !== null);
  const matrix = useFoliaStore((s) => s.sotaModalOpen);
  const studio = useFoliaStore((s) => s.multiPaperStudioOpen);
  const dialog = (open: boolean, Dialog: React.ComponentType) =>
    open && (
      <ErrorBoundary fallback={null}>
        <Suspense fallback={null}>
          <Dialog />
        </Suspense>
      </ErrorBoundary>
    );
  return (
    <>
      {dialog(settings, SettingsModal)}
      {dialog(citations, CitationModal)}
      {dialog(matrix, SotaMatrixModal)}
      {dialog(studio, MultiPaperStudioModal)}
    </>
  );
};

/** Only shown when the first load is slow, so a warm start never flashes it. */
const StartingNotice: React.FC = () => {
  const { t } = useTranslation();
  const [visible, setVisible] = useState(false);
  useEffect(() => {
    const timer = setTimeout(() => setVisible(true), 1200);
    return () => clearTimeout(timer);
  }, []);
  return (
    <div role="status">
      {visible && (
        <p className="flex shrink-0 items-center gap-3 border-b border-line bg-rail px-4 py-2 text-[13px] text-ink-2">
          <Loader2 className="size-4 shrink-0 animate-spin" />
          {t('app.starting')}
        </p>
      )}
    </div>
  );
};

export const App: React.FC = () => {
  const { t } = useTranslation();
  const backendOnline = useFoliaStore((s) => s.backendOnline);
  const loading = useFoliaStore((s) => s.loading);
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
    // A failed preload is retried when the view or the dialog opens.
    for (const load of [loadReader, loadSettings, loadCitations, loadMatrix]) void load().catch(() => {});
  }, [bootstrap]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const s = useFoliaStore.getState();
      const dialogOpen = Boolean(document.querySelector('[aria-modal="true"]'));
      if (e.altKey && !e.ctrlKey && !e.metaKey && !e.shiftKey && !dialogOpen) {
        const go = { Digit1: 'library', Digit2: 'discover', Digit3: 'agents' }[e.code];
        if (!go) return;
        e.preventDefault();
        if (go === 'discover') s.openDiscover();
        else if (go === 'agents') s.openAgents();
        else {
          s.setHomeView('library');
          s.setActiveTab(null);
        }
        return;
      }
      if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey && !dialogOpen) {
        const el = document.activeElement;
        const typing = el instanceof HTMLElement && (el.isContentEditable || el.matches('input, textarea, select'));
        if (!typing && focusVisible('[data-view-search]')) e.preventDefault();
        return;
      }
      if (!(e.ctrlKey || e.metaKey) || e.shiftKey || e.altKey) return;
      const key = e.key.toLowerCase();
      if (key === 'k') {
        e.preventDefault();
        s.setCommandPaletteOpen(!s.commandPaletteOpen);
      } else if (key === ',') {
        e.preventDefault();
        s.setSettingsOpen(true);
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

  const viewFailed = (message: string) => (
    <main className="min-h-0 flex-1 p-8">
      <ErrorNotice
        className="mx-auto max-w-2xl"
        title={message}
        action={
          <Button variant="outline" size="sm" onClick={() => window.location.reload()}>
            {t('app.reload')}
          </Button>
        }
      />
    </main>
  );

  return (
    <div className="flex h-dvh w-full flex-col overflow-hidden bg-canvas text-ink">
      <button
        type="button"
        onClick={() => {
          document.querySelectorAll('main').forEach((el) => el.setAttribute('tabindex', '-1'));
          focusVisible('main');
        }}
        className="sr-only z-tooltip rounded-md bg-accent-solid px-3 py-2 text-[13px] font-medium text-white focus:not-sr-only focus:absolute focus:left-2 focus:top-1"
      >
        {t('app.skipToContent')}
      </button>
      <TopBar />
      {isDesktopApp && loading && backendOnline && <StartingNotice />}
      {!backendOnline && (
        <div role="alert" className="flex shrink-0 items-center gap-3 border-b border-line bg-warn/10 px-4 py-2 text-[13px]">
          <AlertCircle className="size-4 shrink-0 text-warn" />
          <span className="min-w-0 flex-1">{t(isDesktopApp ? 'app.backendOfflineDesktop' : 'app.backendOffline')}</span>
          <Button variant="outline" size="sm" busy={loading} onClick={() => void bootstrap()}>
            {t('app.retry')}
          </Button>
        </div>
      )}
      {activePaper && (
        <ErrorBoundary resetKey={activePaper.id} fallback={viewFailed(t('app.viewFailed'))}>
          <Suspense fallback={<ReaderSkeleton title={activePaper.title} />}>
            <ReaderWorkspace key={activePaper.id} paper={activePaper} />
          </Suspense>
        </ErrorBoundary>
      )}
      {showLibrary && <LibraryView />}
      {discoverVisited && (
        <div className={showDiscover ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}>
          <ErrorBoundary fallback={viewFailed(t('discover.loadFailed'))}>
            <Suspense fallback={<ViewSkeleton title={t('app.discover')} />}>
              <DiscoverView />
            </Suspense>
          </ErrorBoundary>
        </div>
      )}
      {agentsVisited && (
        <div className={showAgents ? 'flex min-h-0 flex-1 flex-col' : 'hidden'}>
          <ErrorBoundary fallback={viewFailed(t('agents.loadFailed'))}>
            <Suspense fallback={<ViewSkeleton title={t('app.agents')} />}>
              <AgentHubView />
            </Suspense>
          </ErrorBoundary>
        </div>
      )}
      <WindowDropzone />
      <Notifications />
      <CommandPalette />
      <Dialogs />
      <Tooltips />
      <ReadingContextReporter />
    </div>
  );
};

export default App;
