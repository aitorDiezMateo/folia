import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  BookOpen,
  Bot,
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
  ClipboardList,
  Workflow,
} from 'lucide-react';
import { searchable } from '../../services/platform';
import { useFoliaStore } from '../../stores/useFoliaStore';
import { Kbd } from './ui';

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
  const [previousFocus] = useState(() => document.activeElement as HTMLElement | null);

  useEffect(() => () => previousFocus?.focus?.(), [previousFocus]);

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
        hint: hintParts.length ? hintParts.join(', ') : undefined,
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
        hint: 'Alt+1',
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
        hint: 'Alt+2',
        icon: <Compass className={ICON} />,
        run: () => s.openDiscover(),
      },
      {
        id: 'agents',
        group: g,
        label: t('app.agents'),
        hint: 'Alt+3',
        icon: <Bot className={ICON} />,
        run: () => s.openAgents(),
      },
      { id: 'review', group: g, label: t('review.title'), icon: <ClipboardList className={ICON} />, run: () => s.openLibraryTab('review') },
      { id: 'tables', group: g, label: t('tables.title'), icon: <Table2 className={ICON} />, run: () => s.openLibraryTab('tables') },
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
      { id: 'settings', group: g, label: t('settings.title'), hint: 'Ctrl+,', icon: <Settings className={ICON} />, run: () => s.setSettingsOpen(true) }
    );
    return list;
  }, [t, activeTabId, allPapersById, projects, isDark, uiLanguage]);

  const results = useMemo(() => {
    const words = searchable(query.trim()).split(/\s+/).filter(Boolean);
    const matched = words.length
      ? actions.filter((a) => {
          const hay = searchable(`${a.label} ${a.hint || ''} ${a.group}`);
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
      className="fade-in fixed inset-0 z-modal flex items-start justify-center bg-scrim px-4 pt-[14vh] backdrop-blur-[2px]"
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
            aria-activedescendant={results[cursor] ? `palette-${results[cursor].id}` : undefined}
            aria-label={t('app.commandPalette')}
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
              } else if (e.key === 'Tab') {
                // The field is the only stop in the dialog; the arrows reach the results.
                e.preventDefault();
              }
            }}
            placeholder={t('palette.placeholder')}
            className="h-12 w-full bg-transparent text-[15px]"
          />
        </div>
        <div ref={listRef} id="palette-list" role="listbox" aria-label={t('app.commandPalette')} className="max-h-[46vh] overflow-y-auto p-1.5">
          {results.length === 0 && <p className="px-3 py-6 text-[13px] text-ink-2">{t('palette.empty')}</p>}
          {results.map((item, i) => (
            <React.Fragment key={item.id}>
              {(i === 0 || results[i - 1].group !== item.group) && (
                <div role="presentation" className="px-2.5 pb-1 pt-2.5 text-xs font-medium text-ink-3">{item.group}</div>
              )}
              <div
                id={`palette-${item.id}`}
                role="option"
                aria-selected={i === cursor}
                onPointerMove={() => setCursor(i)}
                onClick={() => run(item)}
                className={`flex w-full items-center gap-3 cursor-pointer rounded-md px-2.5 py-2 text-left text-sm ${i === cursor ? 'bg-active' : ''}`}
              >
                <span className={i === cursor ? 'text-accent' : 'text-ink-3'}>{item.icon}</span>
                <span className="min-w-0 flex-1 truncate">{item.label}</span>
                {item.hint && <span className="max-w-[40%] shrink-0 truncate text-xs tabular-nums text-ink-3">{item.hint}</span>}
              </div>
            </React.Fragment>
          ))}
        </div>
        <div aria-hidden className="flex items-center gap-4 border-t border-line px-4 py-2 text-xs text-ink-3">
          <span className="flex items-center gap-1.5">
            <Kbd>↑</Kbd>
            <Kbd>↓</Kbd>
            {t('palette.move')}
          </span>
          <span className="flex items-center gap-1.5">
            <Kbd>↵</Kbd>
            {t('palette.run')}
          </span>
          <span className="flex items-center gap-1.5">
            <Kbd>Esc</Kbd>
            {t('app.close')}
          </span>
        </div>
      </div>
    </div>
  );
};

export const CommandPalette: React.FC = () => {
  const open = useFoliaStore((s) => s.commandPaletteOpen);
  return open ? <Palette /> : null;
};
