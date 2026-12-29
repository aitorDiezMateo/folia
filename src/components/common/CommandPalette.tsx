import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  BookOpen,
  Columns2,
  Compass,
  FileText,
  Folder,
  GitBranch,
  Languages,
  Library,
  MessageSquare,
  Moon,
  PanelLeft,
  ScanSearch,
  Search,
  Settings,
  Sun,
  Table2,
  Workflow,
} from 'lucide-react';
import { useFoliaStore } from '../../stores/useFoliaStore';

interface PaletteAction {
  id: string;
  label: string;
  hint?: string;
  group: string;
  icon: React.ReactNode;
  run: () => void;
}

const ICON = 'size-4';

const Palette: React.FC = () => {
  const { t } = useTranslation();
  const store = useFoliaStore();
  const { setCommandPaletteOpen, projects, allPapersById, activeTabId, isDark, uiLanguage } = store;
  const [query, setQuery] = useState('');
  const [cursor, setCursor] = useState(0);
  const listRef = useRef<HTMLDivElement>(null);

  const actions = useMemo<PaletteAction[]>(() => {
    const s = useFoliaStore.getState();
    const list: PaletteAction[] = [];
    if (activeTabId) {
      const g = t('palette.thisPaper');
      list.push(
        { id: 'pdf', group: g, label: t('reader.pdf'), icon: <FileText className={ICON} />, run: () => s.setViewMode('pdf') },
        { id: 'living', group: g, label: t('reader.livingPaper'), icon: <BookOpen className={ICON} />, run: () => s.setViewMode('living') },
        { id: 'split', group: g, label: t('reader.split'), hint: t('palette.splitHint'), icon: <Columns2 className={ICON} />, run: () => s.setViewMode('split') },
        { id: 'arch', group: g, label: t('studio.architecture'), hint: t('reader.studio'), icon: <Workflow className={ICON} />, run: () => s.openStudio('architecture') },
        { id: 'graph', group: g, label: t('studio.prereq'), hint: t('reader.studio'), icon: <GitBranch className={ICON} />, run: () => s.openStudio('prereq') },
        { id: 'r2', group: g, label: t('studio.reviewer2'), hint: t('reader.studio'), icon: <ScanSearch className={ICON} />, run: () => s.openStudio('reviewer2') },
        { id: 'copilot', group: g, label: t('reader.toggleCopilot'), hint: 'Ctrl+L', icon: <MessageSquare className={ICON} />, run: () => s.setShowCopilot(!s.showCopilot) },
        { id: 'explorer', group: g, label: t('reader.toggleExplorer'), hint: 'Ctrl+B', icon: <PanelLeft className={ICON} />, run: s.toggleExplorer }
      );
    }
    const projectNameById = Object.fromEntries(projects.map((p) => [p.id, p.name]));
    Object.values(allPapersById).forEach((p) => {
      const hintParts = [
        projects.length > 1 ? projectNameById[p.project_id] : '',
        p.year ? String(p.year) : '',
      ].filter(Boolean);
      list.push({
        id: `paper-${p.id}`,
        group: t('palette.papers'),
        label: p.title,
        hint: hintParts.length ? hintParts.join(' · ') : undefined,
        icon: <FileText className={ICON} />,
        run: () => s.openPaperTab(p.id),
      });
    });
    projects.forEach((p) =>
      list.push({
        id: `project-${p.id}`,
        group: t('library.projects'),
        label: p.name,
        hint: t('library.paperCount', { count: p.paper_count }),
        icon: <Folder className={ICON} />,
        run: () => void s.selectProject(p.id),
      })
    );
    const g = t('palette.workspace');
    list.push(
      {
        id: 'library',
        group: g,
        label: t('app.library'),
        icon: <Library className={ICON} />,
        run: () => {
          s.setHomeView('library');
          s.setActiveTab(null);
        },
      },
      {
        id: 'discover',
        group: g,
        label: t('discover.paletteAction'),
        icon: <Compass className={ICON} />,
        run: () => s.openDiscover(),
      },
      { id: 'sota', group: g, label: t('library.sotaMatrix'), icon: <Table2 className={ICON} />, run: () => s.setSotaModalOpen(true) },
      {
        id: 'theme',
        group: g,
        label: isDark ? t('palette.toLight') : t('palette.toDark'),
        icon: isDark ? <Sun className={ICON} /> : <Moon className={ICON} />,
        run: () => s.setTheme(isDark ? 'light' : 'dark'),
      },
      {
        id: 'lang',
        group: g,
        label: uiLanguage === 'en' ? 'Cambiar la interfaz a español' : 'Switch the interface to English',
        icon: <Languages className={ICON} />,
        run: () => s.setUiLanguage(uiLanguage === 'en' ? 'es' : 'en'),
      },
      { id: 'settings', group: g, label: t('settings.title'), icon: <Settings className={ICON} />, run: () => s.setSettingsOpen(true) }
    );
    return list;
  }, [t, activeTabId, allPapersById, projects, isDark, uiLanguage]);

  const results = useMemo(() => {
    const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    const matched = words.length
      ? actions.filter((a) => {
          const hay = `${a.label} ${a.hint || ''} ${a.group}`.toLowerCase();
          return words.every((w) => hay.includes(w));
        })
      : actions;
    return matched.slice(0, 40);
  }, [actions, query]);

  useEffect(() => {
    listRef.current?.querySelector('[aria-selected="true"]')?.scrollIntoView({ block: 'nearest' });
  }, [cursor]);

  const close = () => setCommandPaletteOpen(false);
  const run = (action?: PaletteAction) => {
    if (!action) return;
    close();
    action.run();
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-start justify-center bg-black/30 px-4 pt-[14vh] backdrop-blur-[3px] dark:bg-black/55"
      onPointerDown={(e) => {
        if (e.target === e.currentTarget) close();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-label={t('app.commandPalette')}
        className="fade-up w-full max-w-xl overflow-hidden rounded-xl bg-elevated shadow-float"
      >
        <div className="flex items-center gap-3 border-b border-line px-4">
          <Search className="size-4 shrink-0 text-ink-3" />
          <input
            autoFocus
            role="combobox"
            aria-expanded="true"
            aria-controls="palette-list"
            value={query}
            onChange={(e) => {
              setQuery(e.target.value);
              setCursor(0);
            }}
            onKeyDown={(e) => {
              if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
                e.preventDefault();
                const step = e.key === 'ArrowDown' ? 1 : -1;
                setCursor((c) => (c + step + results.length) % Math.max(1, results.length));
              } else if (e.key === 'Enter') {
                e.preventDefault();
                run(results[cursor]);
              } else if (e.key === 'Escape') {
                close();
              }
            }}
            placeholder={t('palette.placeholder')}
            className="h-12 w-full bg-transparent text-[15px]"
          />
        </div>
        <div ref={listRef} id="palette-list" role="listbox" className="max-h-[46vh] overflow-y-auto p-1.5">
          {results.length === 0 && <p className="px-3 py-8 text-center text-[13px] text-ink-3">{t('palette.empty')}</p>}
          {results.map((item, i) => (
            <React.Fragment key={item.id}>
              {(i === 0 || results[i - 1].group !== item.group) && (
                <div className="px-2.5 pb-1 pt-2.5 text-xs text-ink-3">{item.group}</div>
              )}
              <button
                type="button"
                role="option"
                aria-selected={i === cursor}
                onPointerMove={() => setCursor(i)}
                onClick={() => run(item)}
                className={`flex w-full items-center gap-3 rounded-md px-2.5 py-2 text-left text-sm ${i === cursor ? 'bg-hover' : ''}`}
              >
                <span className="text-ink-3">{item.icon}</span>
                <span className="min-w-0 flex-1 truncate">{item.label}</span>
                {item.hint && <span className="shrink-0 text-xs tabular-nums text-ink-3">{item.hint}</span>}
              </button>
            </React.Fragment>
          ))}
        </div>
      </div>
    </div>
  );
};

export const CommandPalette: React.FC = () => {
  const open = useFoliaStore((s) => s.commandPaletteOpen);
  return open ? <Palette /> : null;
};
