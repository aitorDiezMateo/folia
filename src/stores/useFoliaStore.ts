import { create } from 'zustand';
import i18n from '../i18n';
import { api } from '../services/api';
import { detectIdentifier } from '../services/paper';
import { totalTokens } from '../services/usage';
import type {
  CopilotAction,
  DiscoverCandidate,
  DiscoverImportResponse,
  DiscoverSeed,
  LanguageCode,
  Paper,
  PaperAlert,
  PaperStatus,
  Project,
  ReaderViewMode,
  SettingsTab,
  StudioLaunchDraft,
  StudioTab,
  ThemeMode,
  TopicGroup,
  UploadItem,
  VisualCrop,
} from '../types/folia';

/** `studioView` while the composer is open; any other string is the id of a saved artifact or a running build. */
export const NEW_ARTIFACT = 'new';

interface Toast {
  id: string;
  message: string;
  tone?: 'info' | 'success' | 'error';
}

export type LibraryTab = 'papers' | 'review' | 'tables';

interface UsageBadge {
  tokens: number;
  cost: number;
  budget: number;
  calls: number;
}

interface FoliaState {
  backendOnline: boolean;
  loading: boolean;
  projects: Project[];
  activeProjectId: string | null;
  groups: TopicGroup[];
  activeGroupId: string | null;
  statusFilter: PaperStatus | 'all';
  papers: Paper[];
  allPapersById: Record<string, Paper>;
  uploadingFiles: UploadItem[];
  /** Retractions, corrections and new versions of every project, the serious ones first. */
  alerts: PaperAlert[];
  /** What the library shows of the open project. */
  libraryTab: LibraryTab;
  /** The extraction table on screen; null for the list of tables. */
  openTableId: string | null;

  // Reading tabs
  openTabs: string[];
  activeTabId: string | null; // null = Library, Discover, or Agents
  homeView: 'library' | 'discover' | 'agents';
  discoverVisited: boolean;
  agentsVisited: boolean;
  pendingAgentReviews: number;
  discoverSeed: DiscoverSeed | null;
  viewMode: ReaderViewMode;
  studioTab: StudioTab;
  studioSeed: { tab: StudioTab; topic?: string; token: number } | null;
  /** What fills the Studio: null for the preset in `studioTab`, `NEW_ARTIFACT`, or an artifact id. */
  studioView: string | null;
  /** Request handed over from a block, an algorithm line or a PDF capture. The Studio takes it once. */
  studioDraft: StudioLaunchDraft | null;
  showExplorer: boolean;
  showCopilot: boolean;
  copilotWidth: number;

  /** Page currently in view. Scrolling updates it; it never moves the viewer. */
  activePdfPage: number;
  /** Explicit navigation request. The viewer scrolls whenever `token` changes. */
  pdfJump: { page: number; token: number };
  lastPageByPaper: Record<string, number>;
  /** Bumped when a paper's PDF is replaced, so the reader reloads it. */
  pdfVersions: Record<string, number>;

  activeSectionKey: string;
  visualCrop: VisualCrop | null;
  pendingCopilotPrompt: { text: string; action: CopilotAction } | null;

  // Preferences & modals
  theme: ThemeMode;
  isDark: boolean;
  uiLanguage: LanguageCode;
  settings: Record<string, any>;
  commandPaletteOpen: boolean;
  settingsOpen: boolean;
  settingsTab: SettingsTab;
  /** The last 30 days of AI work, for the top bar. Null until it has loaded. */
  usageBadge: UsageBadge | null;
  citationPaper: Paper | null;
  sotaModalOpen: boolean;
  multiPaperStudioOpen: boolean;
  toasts: Toast[];

  // Actions
  bootstrap: () => Promise<void>;
  selectProject: (projectId: string) => Promise<void>;
  createProject: (name: string, description: string) => Promise<void>;
  deleteProject: (projectId: string) => Promise<void>;
  refreshProjectData: (projectId?: string) => Promise<void>;
  setActiveGroupId: (groupId: string | null) => void;
  setStatusFilter: (status: PaperStatus | 'all') => void;
  createGroup: (name: string, color: string) => Promise<void>;
  deleteGroup: (groupId: string) => Promise<void>;
  autoGroupProject: () => Promise<void>;
  uploadPapers: (files: FileList | File[]) => Promise<void>;
  importByIdentifier: (identifier: string) => Promise<void>;
  importDiscoverCandidate: (
    candidate: DiscoverCandidate,
    projectId?: string
  ) => Promise<DiscoverImportResponse | null>;
  attachPdf: (paperId: string, file: File) => Promise<void>;
  dismissUpload: (id: string) => void;
  updatePaper: (paperId: string, patch: Record<string, any>) => Promise<void>;
  deletePaper: (paperId: string) => Promise<void>;
  refreshAlerts: () => Promise<void>;
  /** Asks Crossref and arXiv about the papers of the open project. */
  checkAlerts: () => Promise<void>;
  dismissAlert: (alertId: string) => Promise<void>;
  /** Goes to a part of the open project, from anywhere in the app. */
  openLibraryTab: (tab: LibraryTab, tableId?: string | null) => void;

  openPaperTab: (paperId: string, initialPage?: number) => void;
  closePaperTab: (paperId: string) => void;
  setActiveTab: (paperId: string | null) => void;
  setHomeView: (view: 'library' | 'discover' | 'agents') => void;
  openDiscover: (seed?: Omit<DiscoverSeed, 'token'>) => void;
  openAgents: () => void;
  refreshAgentBadge: () => Promise<void>;
  consumeDiscoverSeed: () => void;
  setViewMode: (mode: ReaderViewMode) => void;
  openStudio: (tab: StudioTab, options?: { topic?: string; autoload?: boolean }) => void;
  setStudioTab: (tab: StudioTab) => void;
  setStudioView: (view: string | null) => void;
  launchStudioLab: (draft: Omit<StudioLaunchDraft, 'token'>) => void;
  consumeStudioDraft: () => void;
  openStudioArtifact: (artifactId: string) => void;
  toggleExplorer: () => void;
  setShowCopilot: (show: boolean) => void;
  setCopilotWidth: (width: number) => void;
  jumpToPdfPage: (page: number) => void;
  setVisiblePdfPage: (paperId: string, page: number) => void;
  setActiveSectionKey: (key: string) => void;
  setVisualCrop: (crop: VisualCrop | null) => void;
  triggerCopilotAction: (text: string, action: CopilotAction) => void;
  consumePendingCopilot: () => void;

  setTheme: (theme: ThemeMode) => void;
  setUiLanguage: (lang: LanguageCode) => void;
  saveSettings: (patch: Record<string, any>) => Promise<void>;
  setCommandPaletteOpen: (open: boolean) => void;
  /** Opens on General unless a tab is given. */
  setSettingsOpen: (open: boolean, tab?: SettingsTab) => void;
  refreshUsageBadge: () => Promise<void>;
  setCitationPaper: (paper: Paper | null) => void;
  setSotaModalOpen: (open: boolean) => void;
  setMultiPaperStudioOpen: (open: boolean) => void;
  notify: (message: string, tone?: 'info' | 'success' | 'error') => void;
  dismissToast: (id: string) => void;
}

/** Below this width three panes cannot sit side by side, so the reader opens on one. */
const COMFORTABLE_WIDTH = 1180;
/** Below this width an open explorer would squeeze the split panes. */
export const WIDE_WIDTH = 1440;

const darkQuery = window.matchMedia('(prefers-color-scheme: dark)');

function applyTheme(theme: ThemeMode): boolean {
  const isDark = theme === 'dark' || (theme === 'system' && darkQuery.matches);
  document.documentElement.classList.toggle('dark', isDark);
  localStorage.setItem('folia_theme', theme);
  return isDark;
}

function applyLanguage(lang: LanguageCode) {
  void i18n.changeLanguage(lang);
  document.documentElement.lang = lang;
  localStorage.setItem('folia_ui_lang', lang);
}

const errorText = (err: unknown, fallback: string) => (err instanceof Error && err.message) || fallback;

const indexById = (papers: Paper[]): Record<string, Paper> => Object.fromEntries(papers.map((p) => [p.id, p]));

const initialTheme = (localStorage.getItem('folia_theme') as ThemeMode | null) || 'system';
const startsComfortable = window.innerWidth >= COMFORTABLE_WIDTH;

export const useFoliaStore = create<FoliaState>((set, get) => {
  /** Run one import, reflecting its progress in the bottom-right queue. */
  const track = async (name: string, run: () => Promise<Paper>): Promise<Paper | null> => {
    const id = crypto.randomUUID();
    set((s) => ({ uploadingFiles: [...s.uploadingFiles, { id, name, status: 'uploading' }] }));
    const patch = (next: Partial<UploadItem>) =>
      set((s) => ({ uploadingFiles: s.uploadingFiles.map((u) => (u.id === id ? { ...u, ...next } : u)) }));
    try {
      const paper = await run();
      patch({ status: 'done', name: paper.title || name });
      setTimeout(() => get().dismissUpload(id), 4000);
      return paper;
    } catch (err) {
      patch({ status: 'error', error: errorText(err, i18n.t('library.importFailed')) });
      return null;
    }
  };

  return {
    backendOnline: true,
    loading: true,
    projects: [],
    activeProjectId: null,
    groups: [],
    activeGroupId: null,
    statusFilter: 'all',
    papers: [],
    allPapersById: {},
    uploadingFiles: [],
    alerts: [],
    libraryTab: 'papers',
    openTableId: null,

    openTabs: [],
    activeTabId: null,
    homeView: 'library',
    discoverVisited: false,
    agentsVisited: false,
    pendingAgentReviews: 0,
    discoverSeed: null,
    viewMode: startsComfortable ? 'split' : 'living',
    studioTab: 'architecture',
    studioSeed: null,
    studioView: null,
    studioDraft: null,
    showExplorer: false,
    showCopilot: startsComfortable,
    copilotWidth: Number(localStorage.getItem('folia_copilot_width')) || 340,
    activePdfPage: 1,
    pdfJump: { page: 1, token: 0 },
    lastPageByPaper: {},
    pdfVersions: {},
    activeSectionKey: '',
    visualCrop: null,
    pendingCopilotPrompt: null,

    theme: initialTheme,
    isDark: applyTheme(initialTheme),
    uiLanguage: (localStorage.getItem('folia_ui_lang') as LanguageCode | null) || 'en',
    settings: {},
    commandPaletteOpen: false,
    settingsOpen: false,
    settingsTab: 'general',
    usageBadge: null,
    citationPaper: null,
    sotaModalOpen: false,
    multiPaperStudioOpen: false,
    toasts: [],

    notify: (message, tone = 'info') => {
      const id = crypto.randomUUID();
      set((s) => ({ toasts: [...s.toasts.slice(-2), { id, message, tone }] }));
      setTimeout(() => get().dismissToast(id), tone === 'error' ? 8000 : 3200);
    },

    dismissToast: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),

    bootstrap: async () => {
      set({ loading: true });
      try {
        await api.health();
        const [projects, settings, allPapers] = await Promise.all([
          api.listProjects(),
          api.getSettings(),
          api.listPapers(),
        ]);
        const uiLanguage = (settings.ui_language as LanguageCode) || get().uiLanguage;
        const theme = (settings.theme as ThemeMode) || get().theme;
        applyLanguage(uiLanguage);

        // Reopen the last project; otherwise prefer one that has papers over an empty default.
        const remembered = localStorage.getItem('folia_project');
        const project =
          projects.find((p) => p.id === remembered) || projects.find((p) => p.paper_count > 0) || projects[0];

        set({
          backendOnline: true,
          projects,
          settings,
          uiLanguage,
          theme,
          isDark: applyTheme(theme),
          allPapersById: indexById(allPapers),
          activeProjectId: project?.id || null,
        });
        if (project) await get().refreshProjectData(project.id);
        void get().refreshUsageBadge();
        void get().refreshAgentBadge();
        void get().refreshAlerts();
      } catch {
        set({ backendOnline: false });
      } finally {
        set({ loading: false });
      }
    },

    selectProject: async (projectId) => {
      localStorage.setItem('folia_project', projectId);
      const switching = projectId !== get().activeProjectId;
      set({
        activeProjectId: projectId,
        activeGroupId: null,
        statusFilter: 'all',
        activeTabId: null,
        ...(switching
          ? {
              papers: Object.values(get().allPapersById).filter((p) => p.project_id === projectId),
              groups: [],
              openTableId: null,
            }
          : {}),
      });
      try {
        await get().refreshProjectData(projectId);
      } catch (err) {
        get().notify(errorText(err, i18n.t('app.requestFailed')), 'error');
      }
    },

    refreshProjectData: async (explicitProjectId) => {
      const pid = explicitProjectId || get().activeProjectId;
      if (!pid) return;
      const [projects, groups, allPapers] = await Promise.all([
        api.listProjects(),
        api.listGroups(pid),
        api.listPapers(),
      ]);
      set({ projects, allPapersById: indexById(allPapers) });
      // The user may have switched project while this was loading.
      if (get().activeProjectId === pid) {
        set({ groups, papers: allPapers.filter((p) => p.project_id === pid) });
      }
    },

    createProject: async (name, description) => {
      const created = await api.createProject({ name, description });
      set((s) => ({ projects: [...s.projects, created] }));
      await get().selectProject(created.id);
    },

    deleteProject: async (projectId) => {
      await api.deleteProject(projectId);
      const [projects, allPapers] = await Promise.all([api.listProjects(), api.listPapers()]);
      const byId = indexById(allPapers);
      set((s) => ({
        projects,
        allPapersById: byId,
        openTabs: s.openTabs.filter((id) => byId[id]),
        activeTabId: s.activeTabId && byId[s.activeTabId] ? s.activeTabId : null,
      }));
      if (get().activeProjectId !== projectId) return;
      if (projects[0]) await get().selectProject(projects[0].id);
      else set({ activeProjectId: null, papers: [], groups: [], activeGroupId: null });
    },

    // Both filter the list of papers, so they bring it back.
    setActiveGroupId: (groupId) => set({ activeGroupId: groupId, libraryTab: 'papers' }),
    setStatusFilter: (status) => set({ statusFilter: status, libraryTab: 'papers' }),

    createGroup: async (name, color) => {
      const pid = get().activeProjectId;
      if (!pid) return;
      const grp = await api.createGroup(pid, { name, color });
      set((s) => ({ groups: [...s.groups, grp] }));
    },

    deleteGroup: async (groupId) => {
      await api.deleteGroup(groupId);
      set((s) => ({
        groups: s.groups.filter((g) => g.id !== groupId),
        activeGroupId: s.activeGroupId === groupId ? null : s.activeGroupId,
      }));
      await get().refreshProjectData();
    },

    autoGroupProject: async () => {
      const pid = get().activeProjectId;
      if (!pid) return;
      const groups = await api.autoGroupProject(pid);
      await get().refreshProjectData(pid);
      get().notify(i18n.t('library.autoGrouped', { count: groups.length }), 'success');
    },

    uploadPapers: async (files) => {
      const pid = get().activeProjectId;
      if (!pid) {
        get().notify(i18n.t('library.noProject'), 'error');
        return;
      }
      const queue = Array.from(files).filter((f) => f.name.toLowerCase().endsWith('.pdf'));
      if (!queue.length) {
        get().notify(i18n.t('library.onlyPdf'), 'error');
        return;
      }
      const worker = async () => {
        for (let file = queue.shift(); file; file = queue.shift()) {
          const current = file;
          const paper = await track(current.name, () => api.uploadPaper(pid, current));
          if (paper) await get().refreshProjectData(get().activeProjectId || pid).catch(() => {});
        }
      };
      await Promise.all([worker(), worker()]);
    },

    importByIdentifier: async (raw) => {
      const pid = get().activeProjectId;
      const identifier = detectIdentifier(raw) || raw.trim();
      if (!pid || !identifier) return;
      const paper = await track(identifier, () => api.importPaperByIdentifier(pid, identifier));
      if (paper) await get().refreshProjectData(get().activeProjectId || pid).catch(() => {});
    },

    importDiscoverCandidate: async (candidate, projectId) => {
      const targetProjectId = projectId || get().activeProjectId;
      if (!targetProjectId) {
        get().notify(i18n.t('library.noProject'), 'error');
        return null;
      }
      const id = crypto.randomUUID();
      set((s) => ({
        uploadingFiles: [...s.uploadingFiles, { id, name: candidate.title, status: 'uploading' }],
      }));
      const patchUpload = (next: Partial<UploadItem>) =>
        set((s) => ({ uploadingFiles: s.uploadingFiles.map((u) => (u.id === id ? { ...u, ...next } : u)) }));
      try {
        const res = await api.importDiscoverPaper(targetProjectId, candidate);
        set((s) => ({
          allPapersById: { ...s.allPapersById, [res.paper.id]: res.paper },
        }));
        if (targetProjectId === get().activeProjectId) {
          await get().refreshProjectData(targetProjectId).catch(() => {});
        } else {
          void api
            .listProjects()
            .then((projects) => set({ projects }))
            .catch(() => {
              if (!res.already_existed) {
                set((s) => ({
                  projects: s.projects.map((p) =>
                    p.id === targetProjectId ? { ...p, paper_count: p.paper_count + 1 } : p
                  ),
                }));
              }
            });
        }
        patchUpload({ status: 'done', name: res.paper.title || candidate.title });
        setTimeout(() => get().dismissUpload(id), 4000);
        if (res.already_existed) {
          get().notify(i18n.t('discover.alreadyInLibraryToast'), 'info');
        } else if (res.pdf_downloaded) {
          get().notify(i18n.t('discover.importedWithPdf'), 'success');
        } else {
          get().notify(i18n.t('discover.importedMetadataOnly'), 'success');
        }
        return res;
      } catch (err) {
        patchUpload({ status: 'error', error: errorText(err, i18n.t('library.importFailed')) });
        return null;
      }
    },

    attachPdf: async (paperId, file) => {
      const updated = await track(file.name, () => api.attachPdf(paperId, file));
      if (!updated) return;
      set((s) => ({
        papers: s.papers.map((p) => (p.id === paperId ? updated : p)),
        allPapersById: { ...s.allPapersById, [paperId]: updated },
        pdfVersions: { ...s.pdfVersions, [paperId]: Date.now() },
        lastPageByPaper: { ...s.lastPageByPaper, [paperId]: 1 },
      }));
    },

    dismissUpload: (id) => set((s) => ({ uploadingFiles: s.uploadingFiles.filter((u) => u.id !== id) })),

    updatePaper: async (paperId, patch) => {
      try {
        const updated = await api.updatePaper(paperId, patch);
        set((s) => ({
          papers: s.papers.map((p) => (p.id === paperId ? updated : p)),
          allPapersById: { ...s.allPapersById, [paperId]: updated },
        }));
        const pid = get().activeProjectId;
        if (pid && patch.group_ids) set({ groups: await api.listGroups(pid) });
      } catch (err) {
        get().notify(errorText(err, i18n.t('app.requestFailed')), 'error');
      }
    },

    deletePaper: async (paperId) => {
      try {
        await api.deletePaper(paperId);
      } catch (err) {
        get().notify(errorText(err, i18n.t('app.requestFailed')), 'error');
        return;
      }
      get().closePaperTab(paperId);
      set((s) => {
        const byId = { ...s.allPapersById };
        delete byId[paperId];
        return { papers: s.papers.filter((p) => p.id !== paperId), allPapersById: byId };
      });
      await get().refreshProjectData();
      get().notify(i18n.t('library.paperRemoved'));
    },

    refreshAlerts: async () => {
      try {
        set({ alerts: await api.listAlerts() });
      } catch {
        // Notices are extra information: the library works without them.
      }
    },

    checkAlerts: async () => {
      const pid = get().activeProjectId;
      if (!pid) return;
      try {
        const res = await api.checkAlerts({ project_id: pid });
        await get().refreshAlerts();
        get().notify(
          res.checked
            ? `${i18n.t('alerts.checked', { count: res.checked })} ${i18n.t(res.created ? 'alerts.found' : 'alerts.foundNone', { count: res.created })}`
            : i18n.t('alerts.nothingToCheck')
        );
      } catch (err) {
        get().notify(errorText(err, i18n.t('app.requestFailed')), 'error');
      }
    },

    dismissAlert: async (alertId) => {
      const before = get().alerts;
      set({ alerts: before.filter((a) => a.id !== alertId) });
      try {
        await api.dismissAlert(alertId);
      } catch (err) {
        set({ alerts: before });
        get().notify(errorText(err, i18n.t('app.requestFailed')), 'error');
      }
    },

    openLibraryTab: (tab, tableId = null) =>
      set({ activeTabId: null, homeView: 'library', libraryTab: tab, openTableId: tableId }),

    openPaperTab: (paperId, initialPage) => {
      set((s) => {
        const page = initialPage ?? s.lastPageByPaper[paperId] ?? 1;
        return {
          openTabs: s.openTabs.includes(paperId) ? s.openTabs : [...s.openTabs, paperId],
          activeTabId: paperId,
          activePdfPage: page,
          pdfJump: { page, token: s.pdfJump.token + 1 },
          activeSectionKey: s.activeTabId === paperId ? s.activeSectionKey : '',
          visualCrop: s.activeTabId === paperId ? s.visualCrop : null,
          // Artifacts and drafts belong to the paper they were opened from.
          studioView: s.activeTabId === paperId ? s.studioView : null,
          studioDraft: s.activeTabId === paperId ? s.studioDraft : null,
          // Opening at an explicit page only makes sense if the PDF is on screen.
          viewMode: initialPage && (s.viewMode === 'living' || s.viewMode === 'studio')
            ? window.innerWidth >= COMFORTABLE_WIDTH
              ? 'split'
              : 'pdf'
            : s.viewMode,
        };
      });
    },

    closePaperTab: (paperId) => {
      const { openTabs, activeTabId } = get();
      const index = openTabs.indexOf(paperId);
      if (index === -1) return;
      const next = openTabs.filter((id) => id !== paperId);
      set({ openTabs: next });
      if (activeTabId === paperId) get().setActiveTab(next[Math.min(index, next.length - 1)] || null);
    },

    setActiveTab: (paperId) => {
      if (paperId === get().activeTabId) return;
      if (paperId) get().openPaperTab(paperId);
      else set({ activeTabId: null });
    },

    setHomeView: (view) =>
      set((s) => ({
        homeView: view,
        discoverVisited: s.discoverVisited || view === 'discover',
        agentsVisited: s.agentsVisited || view === 'agents',
      })),

    openDiscover: (seed) =>
      set({
        activeTabId: null,
        homeView: 'discover',
        discoverVisited: true,
        ...(seed ? { discoverSeed: { ...seed, token: Date.now() } } : {}),
      }),

    openAgents: () =>
      set({
        activeTabId: null,
        homeView: 'agents',
        agentsVisited: true,
      }),

    refreshAgentBadge: async () => {
      try {
        const res = await api.listPendingAgentReviews();
        set({ pendingAgentReviews: res.count || 0 });
      } catch {
        // Non-fatal on older sidecars
      }
    },

    consumeDiscoverSeed: () => set({ discoverSeed: null }),

    setViewMode: (mode) =>
      set((s) => ({
        viewMode: mode,
        showExplorer: mode === 'split' && window.innerWidth < WIDE_WIDTH ? false : s.showExplorer,
      })),
    openStudio: (tab, options) =>
      set((s) => ({
        viewMode: 'studio',
        studioTab: tab,
        studioView: null,
        studioSeed: options?.autoload ? { tab, topic: options.topic, token: Date.now() } : s.studioSeed,
      })),
    setStudioTab: (tab) => set({ studioTab: tab, studioView: null }),
    setStudioView: (view) => set({ studioView: view }),
    launchStudioLab: (draft) =>
      set({ viewMode: 'studio', studioView: NEW_ARTIFACT, studioDraft: { ...draft, token: Date.now() } }),
    consumeStudioDraft: () => set({ studioDraft: null }),
    openStudioArtifact: (artifactId) => set({ viewMode: 'studio', studioView: artifactId }),
    toggleExplorer: () => set((s) => ({ showExplorer: !s.showExplorer })),
    setShowCopilot: (show) => set({ showCopilot: show }),
    setCopilotWidth: (width) => {
      localStorage.setItem('folia_copilot_width', String(width));
      set({ copilotWidth: width });
    },

    jumpToPdfPage: (page) =>
      set((s) => {
        const target = Math.max(1, Math.round(page) || 1);
        const pdfHidden = s.viewMode === 'studio' || s.viewMode === 'living';
        return {
          activePdfPage: target,
          pdfJump: { page: target, token: s.pdfJump.token + 1 },
          viewMode: pdfHidden ? (window.innerWidth >= COMFORTABLE_WIDTH ? 'split' : 'pdf') : s.viewMode,
        };
      }),

    setVisiblePdfPage: (paperId, page) =>
      set((s) =>
        s.activePdfPage === page && s.lastPageByPaper[paperId] === page
          ? s
          : { activePdfPage: page, lastPageByPaper: { ...s.lastPageByPaper, [paperId]: page } }
      ),

    setActiveSectionKey: (key) => set({ activeSectionKey: key }),
    setVisualCrop: (crop) => set(crop ? { visualCrop: crop, showCopilot: true } : { visualCrop: null }),
    triggerCopilotAction: (text, action) => set({ pendingCopilotPrompt: { text, action }, showCopilot: true }),
    consumePendingCopilot: () => set({ pendingCopilotPrompt: null }),

    setTheme: (theme) => {
      set({ theme, isDark: applyTheme(theme) });
      api.patchSettings({ theme }).catch(() => {});
    },

    setUiLanguage: (lang) => {
      applyLanguage(lang);
      set({ uiLanguage: lang });
      api.patchSettings({ ui_language: lang }).catch(() => {});
    },

    saveSettings: async (patch) => {
      const updated = await api.patchSettings(patch);
      const theme = (updated.theme as ThemeMode) || get().theme;
      const uiLanguage = (updated.ui_language as LanguageCode) || get().uiLanguage;
      applyLanguage(uiLanguage);
      set({ settings: updated, theme, isDark: applyTheme(theme), uiLanguage });
      get().notify(i18n.t('settings.saved'), 'success');
    },

    setCommandPaletteOpen: (open) => set({ commandPaletteOpen: open }),
    setSettingsOpen: (open, tab) => {
      set({ settingsOpen: open, ...(open || tab ? { settingsTab: tab || 'general' } : {}) });
      if (!open) void get().refreshUsageBadge();
    },
    refreshUsageBadge: async () => {
      try {
        const usage = await api.getUsage({ days: 30 });
        set({
          usageBadge: {
            tokens: totalTokens(usage.totals),
            cost: usage.month_cost_usd ?? usage.totals.estimated_cost_usd,
            budget: usage.monthly_budget_usd ?? 0,
            calls: usage.totals.calls,
          },
        });
      } catch {
        // The badge is a convenience: keep whatever it showed.
      }
    },
    setCitationPaper: (paper) => set({ citationPaper: paper }),
    setSotaModalOpen: (open) => set({ sotaModalOpen: open }),
    setMultiPaperStudioOpen: (open) => set({ multiPaperStudioOpen: open }),
  };
});

darkQuery.addEventListener('change', () => {
  const { theme } = useFoliaStore.getState();
  if (theme === 'system') useFoliaStore.setState({ isDark: applyTheme(theme) });
});
