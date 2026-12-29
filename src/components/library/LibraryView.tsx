import React, { useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  BookOpen,
  ChevronDown,
  Compass,
  Download,
  FileUp,
  FlaskConical,
  Link2,
  Loader2,
  Plus,
  Quote,
  Search,
  Sparkles,
  StickyNote,
  Table2,
  Tag,
  X,
} from 'lucide-react';
import { api } from '../../services/api';
import { detectIdentifier, cleanSnippet, isMetadataOnly, readableSummary } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { Paper, PaperStatus, SearchHit } from '../../types/folia';
import { AttachPdfButton } from '../common/AttachPdfButton';
import { Button, ConfirmDelete, IconButton, MenuItem, PageChip, Popover, SkeletonLines, Spinner } from '../common/ui';

const GROUP_COLORS = ['#2563EB', '#059669', '#D97706', '#7C3AED', '#E11D48', '#0891B2'];

const STATUSES: PaperStatus[] = ['unread', 'reading', 'read', 'cited'];

const STATUS_DOT: Record<PaperStatus, string> = {
  unread: 'border-[1.5px] border-ink-3',
  reading: 'bg-blue-500',
  read: 'bg-emerald-500',
  cited: 'bg-violet-500',
};

const StatusDot: React.FC<{ status: PaperStatus; className?: string }> = ({ status, className = '' }) => (
  <span className={`inline-block size-2.5 rounded-full ${STATUS_DOT[status]} ${className}`} />
);

/* ---------- Left rail ---------- */

const RailHeading: React.FC<{ children: React.ReactNode; action?: React.ReactNode }> = ({ children, action }) => (
  <div className="flex h-7 items-center justify-between pl-2.5 pr-1">
    <h2 className="text-xs text-ink-3">{children}</h2>
    {action}
  </div>
);

const RailRow: React.FC<{
  active: boolean;
  onClick: () => void;
  icon?: React.ReactNode;
  label: string;
  count: number;
  remove?: React.ReactNode;
}> = ({ active, onClick, icon, label, count, remove }) => (
  <div className={`group relative flex items-center rounded-md ${active ? 'bg-active' : 'hover:bg-hover'}`}>
    <button
      type="button"
      aria-current={active}
      onClick={onClick}
      className={`flex h-7 min-w-0 flex-1 items-center gap-2.5 pl-2.5 text-left text-[13px] ${active ? 'font-medium text-ink' : 'text-ink-2'}`}
    >
      {icon}
      <span className="truncate">{label}</span>
    </button>
    <span
      className={`shrink-0 pr-2.5 text-xs tabular-nums text-ink-3 ${remove ? 'group-focus-within:opacity-0 group-hover:opacity-0' : ''}`}
    >
      {count}
    </span>
    {remove && (
      <span className="absolute right-0.5 opacity-0 focus-within:opacity-100 group-hover:opacity-100">{remove}</span>
    )}
  </div>
);

const RAIL_INPUT =
  'h-7 w-full rounded-md border border-line-strong bg-elevated px-2 text-[13px] focus:border-accent';

const LibraryRail: React.FC = () => {
  const { t } = useTranslation();
  const {
    projects,
    activeProjectId,
    groups,
    activeGroupId,
    statusFilter,
    papers,
    selectProject,
    createProject,
    deleteProject,
    setActiveGroupId,
    setStatusFilter,
    createGroup,
    deleteGroup,
    autoGroupProject,
    setSotaModalOpen,
    setMultiPaperStudioOpen,
    notify,
  } = useFoliaStore();

  const [creating, setCreating] = useState<'project' | 'group' | null>(null);
  const [name, setName] = useState('');
  const [color, setColor] = useState(GROUP_COLORS[0]);
  const [clustering, setClustering] = useState(false);

  const run = async (task: () => Promise<void>) => {
    try {
      await task();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const openForm = (kind: 'project' | 'group') => {
    setName('');
    setCreating((c) => (c === kind ? null : kind));
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    const value = name.trim();
    if (!value) return;
    const kind = creating;
    setCreating(null);
    void run(() => (kind === 'project' ? createProject(value, '') : createGroup(value, color)));
  };

  const exportBib = () =>
    run(async () => {
      if (!activeProjectId) return;
      const bib = await api.exportProjectBib(activeProjectId);
      const url = URL.createObjectURL(new Blob([bib], { type: 'text/plain;charset=utf-8' }));
      const a = document.createElement('a');
      a.href = url;
      const projectName = projects.find((p) => p.id === activeProjectId)?.name || 'references';
      a.download = `${projectName.toLowerCase().replace(/\s+/g, '-')}.bib`;
      a.click();
      URL.revokeObjectURL(url);
    });

  const inGroup = activeGroupId ? papers.filter((p) => p.group_ids.includes(activeGroupId)) : papers;

  return (
    <aside className="flex w-[236px] shrink-0 flex-col overflow-y-auto border-r border-line bg-rail px-2 pb-2 pt-3">
      <section>
        <RailHeading
          action={
            <IconButton label={t('library.newProject')} className="size-6" onClick={() => openForm('project')}>
              <Plus className="size-3.5" />
            </IconButton>
          }
        >
          {t('library.projects')}
        </RailHeading>
        {creating === 'project' && (
          <form onSubmit={submit} className="px-1 pb-1.5">
            <input
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === 'Escape' && setCreating(null)}
              onBlur={() => !name.trim() && setCreating(null)}
              placeholder={t('library.projectName')}
              aria-label={t('library.projectName')}
              className={RAIL_INPUT}
            />
          </form>
        )}
        {projects.map((p) => (
          <RailRow
            key={p.id}
            active={p.id === activeProjectId}
            onClick={() => void selectProject(p.id)}
            label={p.name}
            count={p.paper_count}
            remove={
              projects.length > 1 && (
                <ConfirmDelete
                  label={t('library.deleteProject')}
                  confirmLabel={t('library.confirmDelete')}
                  className="size-6"
                  onConfirm={() => void run(() => deleteProject(p.id))}
                />
              )
            }
          />
        ))}
      </section>

      <section className="mt-5">
        <RailHeading>{t('library.reading')}</RailHeading>
        {(['all', ...STATUSES] as const).map((st) => (
          <RailRow
            key={st}
            active={statusFilter === st}
            onClick={() => setStatusFilter(st)}
            icon={
              st === 'all' ? <BookOpen className="size-3 shrink-0 text-ink-3" /> : <StatusDot status={st} className="mx-px shrink-0" />
            }
            label={t(`library.status.${st}`)}
            count={st === 'all' ? inGroup.length : inGroup.filter((p) => p.status === st).length}
          />
        ))}
      </section>

      <section className="mt-5">
        <RailHeading
          action={
            <span className="flex">
              <IconButton
                label={clustering ? t('library.autoGrouping') : t('library.autoGroup')}
                className="size-6"
                disabled={clustering || papers.length < 2}
                onClick={() => {
                  setClustering(true);
                  void run(autoGroupProject).finally(() => setClustering(false));
                }}
              >
                {clustering ? <Loader2 className="size-3.5 animate-spin" /> : <Sparkles className="size-3.5" />}
              </IconButton>
              <IconButton label={t('library.newGroup')} className="size-6" onClick={() => openForm('group')}>
                <Plus className="size-3.5" />
              </IconButton>
            </span>
          }
        >
          {t('library.topicGroups')}
        </RailHeading>
        {creating === 'group' && (
          <form onSubmit={submit} className="space-y-2 px-1 pb-2">
            <input
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === 'Escape' && setCreating(null)}
              placeholder={t('library.groupName')}
              aria-label={t('library.groupName')}
              className={RAIL_INPUT}
            />
            <div className="flex items-center gap-2 px-1">
              {GROUP_COLORS.map((c) => (
                <button
                  key={c}
                  type="button"
                  aria-label={c}
                  aria-pressed={color === c}
                  onClick={() => setColor(c)}
                  className="size-3.5 rounded-full outline-offset-2"
                  style={{ backgroundColor: c, outline: color === c ? `1.5px solid ${c}` : 'none' }}
                />
              ))}
              <Button type="submit" variant="link" className="ml-auto text-xs" disabled={!name.trim()}>
                {t('library.create')}
              </Button>
            </div>
          </form>
        )}
        {groups.length === 0 && creating !== 'group' && (
          <p className="px-2.5 py-1 text-xs leading-relaxed text-ink-3">{t('library.noGroups')}</p>
        )}
        {groups.map((g) => (
          <RailRow
            key={g.id}
            active={activeGroupId === g.id}
            onClick={() => setActiveGroupId(activeGroupId === g.id ? null : g.id)}
            icon={<span className="mx-0.5 size-2 shrink-0 rounded-full" style={{ backgroundColor: g.color }} />}
            label={g.name}
            count={g.paper_count}
            remove={
              <ConfirmDelete
                label={t('library.deleteGroup')}
                confirmLabel={t('library.confirmDelete')}
                icon={<X className="size-3.5" />}
                className="size-6"
                onConfirm={() => void run(() => deleteGroup(g.id))}
              />
            }
          />
        ))}
      </section>

      <div className="mt-auto pt-6">
        <Button
          icon={<Table2 className="size-3.5" />}
          disabled={!papers.length}
          onClick={() => setSotaModalOpen(true)}
          className="h-7 w-full justify-start"
        >
          {t('library.sotaMatrix')}
        </Button>
        {papers.length >= 2 && (
          <Button
            icon={<FlaskConical className="size-3.5" />}
            title={t('multiStudio.hint')}
            onClick={() => setMultiPaperStudioOpen(true)}
            className="h-7 w-full justify-start"
          >
            {t('multiStudio.title')}
          </Button>
        )}
        <Button
          icon={<Download className="size-3.5" />}
          disabled={!papers.length}
          onClick={() => void exportBib()}
          className="h-7 w-full justify-start"
        >
          {t('library.exportBib')}
        </Button>
      </div>
    </aside>
  );
};

/* ---------- Paper row ---------- */

/** Text that turns into a field in place: click to edit, blur or Enter to save, Escape to cancel. */
const InlineEdit: React.FC<{
  value: string;
  label: string;
  placeholder: string;
  rows: number;
  className: string;
  onSave: (v: string) => void;
  onClose: () => void;
}> = ({ value, label, placeholder, rows, className, onSave, onClose }) => {
  const [draft, setDraft] = useState(value);
  const cancelled = useRef(false);
  return (
    <textarea
      autoFocus
      rows={rows}
      value={draft}
      aria-label={label}
      placeholder={placeholder}
      onChange={(e) => setDraft(e.target.value)}
      onFocus={(e) => e.target.setSelectionRange(draft.length, draft.length)}
      onKeyDown={(e) => {
        if (e.key === 'Escape') cancelled.current = true;
        if (e.key === 'Escape' || (e.key === 'Enter' && !e.shiftKey)) {
          e.preventDefault();
          e.currentTarget.blur();
        }
      }}
      onBlur={() => {
        if (!cancelled.current && draft.trim() !== value.trim()) onSave(draft.trim());
        onClose();
      }}
      className={`field-sizing-content block w-full resize-none bg-transparent shadow-[0_1px_0_var(--accent)] ${className}`}
    />
  );
};

const PaperRow: React.FC<{ paper: Paper }> = ({ paper }) => {
  const { t } = useTranslation();
  const { groups, updatePaper, deletePaper, openPaperTab, openDiscover, setCitationPaper } = useFoliaStore();
  const [editing, setEditing] = useState<'summary' | 'note' | null>(null);

  const stub = isMetadataOnly(paper);
  const summary = readableSummary(paper);
  const topics = groups.filter((g) => paper.group_ids.includes(g.id));
  const authors = paper.authors.slice(0, 3).join(', ') + (paper.authors.length > 3 ? ' et al.' : '');
  const meta = [
    authors || t('library.unknownAuthors'),
    paper.year,
    paper.venue,
    !stub && paper.page_count > 0 && `${paper.page_count} pp.`,
  ].filter(Boolean);

  const toggleTopic = (id: string) =>
    void updatePaper(paper.id, {
      group_ids: paper.group_ids.includes(id)
        ? paper.group_ids.filter((g) => g !== id)
        : [...paper.group_ids, id],
    });

  return (
    <article className="group -mx-4 flex gap-2.5 border-b border-line px-4 py-5 transition-colors last:border-0 hover:bg-hover">
      <Popover
        className="min-w-36"
        trigger={({ toggle, open }) => (
          <button
            type="button"
            onClick={toggle}
            aria-expanded={open}
            title={t(`library.status.${paper.status}`)}
            aria-label={t('library.changeStatus', { status: t(`library.status.${paper.status}`) })}
            className="-ml-1.5 flex size-6 items-center justify-center rounded-full hover:bg-active"
          >
            <StatusDot status={paper.status} />
          </button>
        )}
      >
        {(close) =>
          STATUSES.map((st) => (
            <MenuItem
              key={st}
              icon={<StatusDot status={st} />}
              selected={paper.status === st}
              onClick={() => {
                close();
                if (st !== paper.status) void updatePaper(paper.id, { status: st });
              }}
            >
              {t(`library.status.${st}`)}
            </MenuItem>
          ))
        }
      </Popover>

      <div className="min-w-0 flex-1">
        <h3 className="text-[15.5px] font-semibold leading-snug">
          <button
            type="button"
            onClick={() => openPaperTab(paper.id)}
            className="inline-block min-h-[24px] text-left hover:text-accent"
          >
            {paper.title}
          </button>
        </h3>

        <p className="mt-1 text-[13px] leading-relaxed text-ink-2">{meta.join(' · ')}</p>
        {(topics.length > 0 || stub) && (
          <div className="mt-0.5 flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[13px] text-ink-2">
            {topics.map((g) => (
              <span key={g.id} className="inline-flex min-w-0 items-center gap-1.5">
                <span className="size-1.5 shrink-0 rounded-full" style={{ backgroundColor: g.color }} />
                {g.name}
              </span>
            ))}
            {stub && (
              <span className="inline-flex items-center gap-2">
                <span className="text-warn">{t('library.metadataOnly')}</span>
                <AttachPdfButton paperId={paper.id} />
              </span>
            )}
          </div>
        )}

        {editing === 'summary' ? (
          <InlineEdit
            value={paper.short_summary}
            label={t('library.shortSummary')}
            placeholder={t('library.shortSummary')}
            rows={3}
            className="mt-2 max-w-[78ch] text-sm leading-relaxed"
            onSave={(v) => void updatePaper(paper.id, { short_summary: v })}
            onClose={() => setEditing(null)}
          />
        ) : (
          summary && (
            <button
              type="button"
              title={t('library.editSummary')}
              onClick={() => setEditing('summary')}
              className="mt-2 line-clamp-3 max-w-[78ch] cursor-text text-left text-sm leading-relaxed text-ink-2"
            >
              {summary}
            </button>
          )
        )}

        {editing === 'note' ? (
          <div className="mt-2 flex max-w-[78ch] gap-2">
            <StickyNote className="mt-[3px] size-3.5 shrink-0 text-ink-3" />
            <InlineEdit
              value={paper.quick_notes}
              label={t('library.quickNotes')}
              placeholder={t('library.quickNotesPlaceholder')}
              rows={1}
              className="text-[13px] leading-relaxed"
              onSave={(v) => void updatePaper(paper.id, { quick_notes: v })}
              onClose={() => setEditing(null)}
            />
          </div>
        ) : paper.quick_notes ? (
          <button
            type="button"
            title={t('library.editNote')}
            onClick={() => setEditing('note')}
            className="mt-2 flex max-w-[78ch] cursor-text gap-2 text-left text-[13px] leading-relaxed"
          >
            <StickyNote className="mt-[3px] size-3.5 shrink-0 text-ink-3" />
            {paper.quick_notes}
          </button>
        ) : (
          <button
            type="button"
            onClick={() => setEditing('note')}
            className="-mb-3.5 mt-1.5 block text-[13px] text-ink-3 opacity-0 transition-opacity hover:text-ink focus-visible:opacity-100 group-hover:opacity-100"
          >
            + {t('library.note')}
          </button>
        )}
      </div>

      <div className="flex h-fit shrink-0 items-center opacity-0 transition-opacity focus-within:opacity-100 group-hover:opacity-100 has-aria-expanded:opacity-100">
        <IconButton label={t('library.openReader')} onClick={() => openPaperTab(paper.id)}>
          <BookOpen className="size-4" />
        </IconButton>
        <IconButton
          label={t('discover.explorePaper')}
          onClick={() =>
            openDiscover({
              library_paper_id: paper.id,
              title: paper.title,
              doi: paper.doi,
              arxiv_id: paper.arxiv_id,
              relation: 'citations',
            })
          }
        >
          <Compass className="size-4" />
        </IconButton>
        <IconButton label={t('library.cite')} onClick={() => setCitationPaper(paper)}>
          <Quote className="size-4" />
        </IconButton>
        <Popover
          align="right"
          className="w-52"
          trigger={({ toggle, open }) => (
            <IconButton label={t('library.topics')} aria-expanded={open || undefined} onClick={toggle}>
              <Tag className="size-4" />
            </IconButton>
          )}
        >
          {() =>
            groups.length ? (
              groups.map((g) => (
                <label
                  key={g.id}
                  className="flex items-center gap-2.5 rounded-md px-2 py-1.5 text-[13px] hover:bg-hover"
                >
                  <input
                    type="checkbox"
                    className="accent-accent-solid"
                    checked={paper.group_ids.includes(g.id)}
                    onChange={() => toggleTopic(g.id)}
                  />
                  <span className="size-2 shrink-0 rounded-full" style={{ backgroundColor: g.color }} />
                  <span className="truncate">{g.name}</span>
                </label>
              ))
            ) : (
              <p className="px-2 py-1.5 text-[13px] leading-relaxed text-ink-2">{t('library.noGroups')}</p>
            )
          }
        </Popover>
        <ConfirmDelete
          label={t('library.delete')}
          confirmLabel={t('library.confirmDelete')}
          onConfirm={() => void deletePaper(paper.id)}
        />
      </div>
    </article>
  );
};

/* ---------- Library ---------- */

const AddPaper: React.FC = () => {
  const { t } = useTranslation();
  const { uploadPapers, importByIdentifier } = useFoliaStore();
  const fileRef = useRef<HTMLInputElement>(null);
  const [identifier, setIdentifier] = useState('');
  const valid = detectIdentifier(identifier);

  return (
    <div className="flex shrink-0">
      <input
        ref={fileRef}
        type="file"
        multiple
        accept=".pdf,application/pdf"
        className="hidden"
        onChange={(e) => {
          if (e.target.files?.length) void uploadPapers(Array.from(e.target.files));
          e.target.value = '';
        }}
      />
      <Button
        variant="primary"
        icon={<Plus className="size-4" />}
        className="rounded-r-none"
        onClick={() => fileRef.current?.click()}
      >
        {t('library.addPdf')}
      </Button>
      <Popover
        align="right"
        className="w-80 p-1.5"
        trigger={({ toggle, open }) => (
          <Button
            variant="primary"
            aria-expanded={open}
            aria-label={t('library.moreImports')}
            onClick={toggle}
            className="ml-px rounded-l-none px-1.5"
          >
            <ChevronDown className="size-4" />
          </Button>
        )}
      >
        {(close) => (
          <>
            <MenuItem
              icon={<FileUp className="size-4" />}
              onClick={() => {
                close();
                fileRef.current?.click();
              }}
            >
              {t('library.chooseFiles')}
            </MenuItem>
            <form
              className="flex items-center gap-2 px-2 py-1"
              onSubmit={(e) => {
                e.preventDefault();
                if (!valid) return;
                close();
                setIdentifier('');
                void importByIdentifier(valid);
              }}
            >
              <Link2 className="size-4 shrink-0 text-ink-3" />
              <input
                autoFocus
                value={identifier}
                onChange={(e) => setIdentifier(e.target.value)}
                placeholder={t('library.importIdPlaceholder')}
                aria-label={t('library.importIdPlaceholder')}
                className="h-7 min-w-0 flex-1 bg-transparent text-[13px]"
              />
              <Button type="submit" variant="link" disabled={!valid}>
                {t('library.importBtn')}
              </Button>
            </form>
          </>
        )}
      </Popover>
    </div>
  );
};

export const LibraryView: React.FC = () => {
  const { t } = useTranslation();
  const {
    projects,
    activeProjectId,
    groups,
    activeGroupId,
    statusFilter,
    papers,
    loading,
    backendOnline,
    importByIdentifier,
    openPaperTab,
    setActiveGroupId,
    setStatusFilter,
    notify,
  } = useFoliaStore();

  const [query, setQuery] = useState('');
  const [scopeAll, setScopeAll] = useState(false);
  const [hits, setHits] = useState<{ query: string; items: SearchHit[] } | null>(null);
  const [searching, setSearching] = useState(false);
  const searchSeq = useRef(0);

  const project = projects.find((p) => p.id === activeProjectId) || null;
  const group = groups.find((g) => g.id === activeGroupId) || null;
  const identifier = detectIdentifier(query);

  const visible = useMemo(() => {
    const words = identifier ? [] : query.trim().toLowerCase().split(/\s+/).filter(Boolean);
    return papers.filter((p) => {
      if (activeGroupId && !p.group_ids.includes(activeGroupId)) return false;
      if (statusFilter !== 'all' && p.status !== statusFilter) return false;
      const hay = `${p.title} ${p.authors.join(' ')} ${p.venue} ${p.year ?? ''} ${p.quick_notes}`.toLowerCase();
      return words.every((w) => hay.includes(w));
    });
  }, [papers, activeGroupId, statusFilter, query, identifier]);

  const clearSearch = () => {
    searchSeq.current += 1;
    setHits(null);
    setQuery('');
    setSearching(false);
  };

  const runSearch = async (allProjects = scopeAll) => {
    const q = query.trim();
    if (!q) return;
    const seq = ++searchSeq.current;
    setSearching(true);
    try {
      const items = await api.hybridSearch({
        query: q,
        project_id: allProjects ? null : activeProjectId,
        group_id: allProjects ? null : activeGroupId,
        top_k: 10,
      });
      if (seq === searchSeq.current) setHits({ query: q, items });
    } catch (err: any) {
      if (seq === searchSeq.current) notify(err?.message || t('app.requestFailed'), 'error');
    } finally {
      if (seq === searchSeq.current) setSearching(false);
    }
  };

  const submit = (e: React.FormEvent) => {
    e.preventDefault();
    if (identifier) {
      clearSearch();
      void importByIdentifier(identifier);
    } else void runSearch();
  };

  const filtered = Boolean(group || statusFilter !== 'all' || query.trim());

  return (
    <div className="flex min-h-0 flex-1">
      <LibraryRail />

      <main className="min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-5xl px-8 pb-24 pt-9 lg:px-12">
          <header className="flex items-start justify-between gap-6">
            <div className="min-w-0">
              <h1 className="truncate text-2xl font-semibold tracking-[-0.018em]">
                {project?.name || t('app.library')}
              </h1>
              <p className="mt-1 text-sm text-ink-2">
                {[project?.description, t('library.paperCount', { count: papers.length })].filter(Boolean).join(' · ')}
              </p>
            </div>
            <AddPaper />
          </header>

          <form
            onSubmit={submit}
            className="mt-6 flex h-11 items-center gap-3 rounded-lg bg-hover pl-3.5 pr-1.5 ring-1 ring-transparent transition focus-within:bg-canvas focus-within:ring-accent"
          >
            {searching ? <Spinner className="shrink-0" /> : <Search className="size-4 shrink-0 text-ink-3" />}
            <input
              value={query}
              onChange={(e) => {
                setQuery(e.target.value);
                if (!e.target.value.trim()) clearSearch();
              }}
              onKeyDown={(e) => e.key === 'Escape' && clearSearch()}
              placeholder={t('library.omnibar')}
              aria-label={t('library.omnibar')}
              className="h-full min-w-0 flex-1 bg-transparent text-sm"
            />
            {identifier ? (
              <Button type="submit" variant="primary">
                {t('library.importPaper')} ↵
              </Button>
            ) : (
              <>
                {query.trim() && hits?.query !== query.trim() && !searching && (
                  <button type="submit" className="hidden shrink-0 text-xs text-ink-3 hover:text-ink sm:block">
                    {t('library.searchInside')} ↵
                  </button>
                )}
                {query && (
                  <IconButton label={t('library.clearSearch')} onClick={clearSearch}>
                    <X className="size-3.5" />
                  </IconButton>
                )}
                <button
                  type="button"
                  aria-pressed={scopeAll}
                  title={t('library.scopeHint')}
                  onClick={() => {
                    setScopeAll(!scopeAll);
                    if (hits) void runSearch(!scopeAll);
                  }}
                  className="h-8 shrink-0 rounded-md px-2.5 text-xs text-ink-3 hover:bg-hover"
                >
                  <span className={scopeAll ? '' : 'font-medium text-ink'}>{t('library.scopeProject')}</span>
                  <span className="mx-1 opacity-50">/</span>
                  <span className={scopeAll ? 'font-medium text-ink' : ''}>{t('library.scopeWorkspace')}</span>
                </button>
              </>
            )}
          </form>

          {hits && (
            <section className="mt-8">
              <div className="flex items-baseline justify-between border-b border-line pb-2.5">
                <h2 className="text-[13px] font-medium">
                  {t('library.passages', { count: hits.items.length, query: hits.query })}
                </h2>
                <Button variant="link" className="text-[13px]" onClick={clearSearch}>
                  {t('library.clearSearch')}
                </Button>
              </div>
              {hits.items.length === 0 && (
                <p className="py-10 text-center text-sm text-ink-2">{t('library.noPassages')}</p>
              )}
              {hits.items.map((hit) => (
                <div
                  key={hit.chunk_id}
                  className="-mx-4 border-b border-line px-4 py-4 transition-colors last:border-0 hover:bg-hover"
                >
                  <div className="flex items-baseline gap-2">
                    <button
                      type="button"
                      onClick={() => openPaperTab(hit.paper_id, hit.page_number)}
                      className="min-w-0 truncate text-left text-sm font-semibold hover:text-accent"
                    >
                      {hit.paper_title}
                    </button>
                    <span className="min-w-0 max-w-[45%] shrink-0">
                      <PageChip onClick={() => openPaperTab(hit.paper_id, hit.page_number)}>
                        {[t('reader.pageN', { page: hit.page_number }), hit.section_title].filter(Boolean).join(' · ')}
                      </PageChip>
                    </span>
                  </div>
                  <button
                    type="button"
                    tabIndex={-1}
                    onClick={() => openPaperTab(hit.paper_id, hit.page_number)}
                    className="mt-1.5 line-clamp-3 max-w-[78ch] text-left text-sm leading-relaxed text-ink-2"
                  >
                    {cleanSnippet(hit.content)}
                  </button>
                </div>
              ))}
            </section>
          )}

          {!hits && (
            <section className="mt-3">
              {loading && !papers.length ? (
                <div className="space-y-10 py-8">
                  <SkeletonLines lines={3} />
                  <SkeletonLines lines={3} />
                </div>
              ) : papers.length === 0 ? (
                backendOnline && (
                  <div className="py-24 text-center">
                    <h2 className="text-base font-semibold">{t('library.emptyTitle')}</h2>
                    <p className="mx-auto mt-1.5 max-w-md text-sm leading-relaxed text-ink-2">
                      {t('library.emptyDesc')}
                    </p>
                  </div>
                )
              ) : visible.length === 0 ? (
                <div className="py-20 text-center text-sm text-ink-2">
                  <p>{query.trim() ? t('library.noTitleMatch') : t('library.noFilterMatch')}</p>
                  {filtered && !query.trim() && (
                    <Button
                      variant="link"
                      className="mt-2"
                      onClick={() => {
                        setActiveGroupId(null);
                        setStatusFilter('all');
                      }}
                    >
                      {t('library.clearFilters')}
                    </Button>
                  )}
                </div>
              ) : (
                visible.map((paper) => <PaperRow key={paper.id} paper={paper} />)
              )}
            </section>
          )}
        </div>
      </main>
    </div>
  );
};
