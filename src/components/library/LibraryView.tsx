import React, { Suspense, lazy, useEffect, useMemo, useRef, useState } from 'react';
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
  PanelLeft,
  Plus,
  Quote,
  Search,
  ShieldAlert,
  Sparkles,
  StickyNote,
  Table2,
  Tag,
  X,
} from 'lucide-react';
import { api } from '../../services/api';
import { detectIdentifier, cleanSnippet, isMetadataOnly, readableSummary } from '../../services/paper';
import { searchable } from '../../services/platform';
import { fileSlug, saveFile } from '../../services/download';
import { useFoliaStore, type LibraryTab } from '../../stores/useFoliaStore';
import type { Paper, PaperStatus, SearchHit } from '../../types/folia';
import { AttachPdfButton } from '../common/AttachPdfButton';
import { ErrorBoundary } from '../common/ErrorBoundary';
import { PaperAlerts } from '../common/PaperAlerts';
import {
  Button,
  ConfirmDelete,
  EmptyState,
  ErrorNotice,
  IconButton,
  Kbd,
  MenuItem,
  PageChip,
  PageHeader,
  Popover,
  Segmented,
  SkeletonLines,
  SkeletonPapers,
  Spinner,
} from '../common/ui';
import { FIELD } from '../common/field';

const ReviewLogView = lazy(() => import('./ReviewLogView').then((m) => ({ default: m.ReviewLogView })));
const TablesView = lazy(() => import('./TablesView').then((m) => ({ default: m.TablesView })));

const TABS: LibraryTab[] = ['papers', 'review', 'tables'];

/** Stored with each topic, so the values stay as they are. */
const GROUP_COLORS = [
  { value: '#2563EB', name: 'blue' },
  { value: '#059669', name: 'green' },
  { value: '#D97706', name: 'amber' },
  { value: '#7C3AED', name: 'violet' },
  { value: '#E11D48', name: 'red' },
  { value: '#0891B2', name: 'cyan' },
];

const STATUSES: PaperStatus[] = ['unread', 'reading', 'read', 'cited'];

/** Shape says it as well as colour: empty, half full, full, and full with a ring. */
const STATUS_DOT: Record<PaperStatus, string> = {
  unread: 'border-[1.5px] border-ink-3',
  reading: 'border-[1.5px] border-accent bg-[linear-gradient(90deg,var(--accent)_50%,transparent_50%)]',
  read: 'bg-ok',
  cited: 'border-[1.5px] border-cited bg-[radial-gradient(var(--cited)_38%,transparent_45%)]',
};

const StatusDot: React.FC<{ status: PaperStatus; className?: string }> = ({ status, className = '' }) => (
  <span aria-hidden className={`inline-block size-2.5 rounded-full ${STATUS_DOT[status]} ${className}`} />
);

/* ---------- Left rail ---------- */

const RailHeading: React.FC<{ children: React.ReactNode; action?: React.ReactNode }> = ({ children, action }) => (
  <div className="flex h-7 items-center justify-between pl-2.5 pr-1">
    <h2 className="text-xs font-medium text-ink-3">{children}</h2>
    {action}
  </div>
);

const RailRow: React.FC<{
  active: boolean;
  onClick: () => void;
  icon?: React.ReactNode;
  label: string;
  count?: number;
  remove?: React.ReactNode;
}> = ({ active, onClick, icon, label, count, remove }) => (
  <div className={`group relative flex items-center rounded-md ${active ? 'bg-active' : 'hover:bg-hover'}`}>
    <button
      type="button"
      aria-current={active || undefined}
      onClick={onClick}
      className={`flex h-7 min-w-0 flex-1 items-center gap-2.5 pl-2.5 text-left text-[13px] ${active ? 'font-medium text-ink' : 'text-ink-2'}`}
    >
      {icon}
      <span className="truncate">{label}</span>
    </button>
    <span
      className={`shrink-0 pl-2 pr-2.5 text-xs tabular-nums text-ink-3 ${remove ? 'transition-opacity group-has-[.reveal:focus-within]:opacity-0 group-hover:opacity-0 [@media(hover:none)]:pr-8' : ''}`}
    >
      {count}
    </span>
    {remove && (
      <span className="reveal absolute right-0.5">{remove}</span>
    )}
  </div>
);

const LibraryRail: React.FC<{ open: boolean; onClose: () => void }> = ({ open, onClose }) => {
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
    checkAlerts,
    notify,
  } = useFoliaStore();

  const [creating, setCreating] = useState<'project' | 'group' | null>(null);
  const [name, setName] = useState('');
  const [color, setColor] = useState(GROUP_COLORS[0].value);
  const [clustering, setClustering] = useState(false);
  const [checking, setChecking] = useState(false);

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
      saveFile(`${fileSlug(projects.find((p) => p.id === activeProjectId)?.name || '', 'references')}.bib`, bib);
    });

  /** Nothing is known yet, so no zeros and no "you have none". */
  const waiting = (loading || !backendOnline) && !papers.length;
  const inGroup = activeGroupId ? papers.filter((p) => p.group_ids.includes(activeGroupId)) : papers;

  return (
    <aside
      aria-label={t('library.rail')}
      onKeyDown={(e) => e.key === 'Escape' && onClose()}
      className={`w-[244px] shrink-0 flex-col overflow-y-auto border-r border-line bg-rail px-2 pb-2 pt-3 md:flex ${
        open ? 'absolute inset-y-0 left-0 z-panel flex shadow-float md:static md:shadow-none' : 'hidden'
      }`}
    >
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
              className={FIELD}
            />
          </form>
        )}
        {loading && waiting && !projects.length && <SkeletonLines lines={2} className="px-2.5 py-1.5" />}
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
            count={waiting ? undefined : st === 'all' ? inGroup.length : inGroup.filter((p) => p.status === st).length}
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
          <form onSubmit={submit} className="fade-up space-y-2 px-1 pb-2">
            <input
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === 'Escape' && setCreating(null)}
              placeholder={t('library.groupName')}
              aria-label={t('library.groupName')}
              className={FIELD}
            />
            <div className="flex items-center justify-between">
              <div role="group" aria-label={t('library.topicColor')} className="flex">
                {GROUP_COLORS.map((c) => (
                  <button
                    key={c.value}
                    type="button"
                    aria-label={t(`library.colors.${c.name}`)}
                    aria-pressed={color === c.value}
                    onClick={() => setColor(c.value)}
                    className="flex size-6 items-center justify-center rounded-md hover:bg-hover"
                  >
                    <span
                      className="size-3 rounded-full"
                      style={{
                        backgroundColor: c.value,
                        boxShadow: color === c.value ? `0 0 0 2px var(--bg-rail), 0 0 0 3.5px ${c.value}` : undefined,
                      }}
                    />
                  </button>
                ))}
              </div>
              <Button type="submit" variant="outline" size="sm" disabled={!name.trim()}>
                {t('library.create')}
              </Button>
            </div>
          </form>
        )}
        {groups.length === 0 && creating !== 'group' && !waiting && (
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
        <h2 className="px-2.5 pb-1 text-xs font-medium text-ink-3">{t('library.projectTools')}</h2>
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
        <Button
          icon={<ShieldAlert className="size-3.5" />}
          busy={checking}
          disabled={!papers.length}
          onClick={() => {
            setChecking(true);
            void checkAlerts().finally(() => setChecking(false));
          }}
          className="h-7 w-full justify-start"
        >
          {t('alerts.check')}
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
  const alert = useFoliaStore((s) => s.alerts.find((a) => a.serious && a.paper_id === paper.id));

  const stub = isMetadataOnly(paper);
  const summary = readableSummary(paper);
  const topics = groups.filter((g) => paper.group_ids.includes(g.id));
  const authors = paper.authors.slice(0, 3).join(', ') + (paper.authors.length > 3 ? ' et al.' : '');
  const meta = [
    authors || t('library.unknownAuthors'),
    [paper.venue, paper.year].filter(Boolean).join(', '),
    !stub && paper.page_count > 0 && t('library.pages', { count: paper.page_count }),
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
            data-tip={t(`library.status.${paper.status}`)}
            aria-label={t('library.changeStatus', { status: t(`library.status.${paper.status}`) })}
            className="-ml-1.5 flex size-6 items-center aria-expanded:bg-active justify-center rounded-full hover:bg-active"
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
        <h2 className="text-[15.5px] font-semibold leading-snug">
          <button
            type="button"
            onClick={() => openPaperTab(paper.id)}
            className="inline-block min-h-[24px] text-left hover:text-accent"
          >
            {paper.title}
          </button>
        </h2>

        <p className="mt-1 flex flex-wrap gap-x-4 text-[13px] leading-relaxed text-ink-2">
          {meta.map((part, i) => (
            <span key={i} className={i ? 'tabular-nums text-ink-3' : undefined}>
              {part}
            </span>
          ))}
        </p>
        {(topics.length > 0 || stub || alert) && (
          <div className="mt-0.5 flex flex-wrap items-center gap-x-3.5 gap-y-1 text-[13px] text-ink-2">
            {alert && (
              <span className="inline-flex items-center gap-1.5 font-medium text-bad">
                <ShieldAlert className="size-3.5" aria-hidden />
                {t(`alerts.kind.${alert.kind}`)}
              </span>
            )}
            {topics.map((g) => (
              <span key={g.id} className="inline-flex min-w-0 items-center gap-1.5">
                <span aria-hidden className="size-2 shrink-0 rounded-full" style={{ backgroundColor: g.color }} />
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
              data-tip={t('library.editSummary')}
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
            data-tip={t('library.editNote')}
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
            className="reveal -mb-3.5 mt-1.5 flex items-center gap-1 text-[13px] text-ink-3 hover:text-ink"
          >
            <Plus className="size-3.5" />
            {t('library.addNote')}
          </button>
        )}
      </div>

      <div className="reveal flex h-fit shrink-0 items-center">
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
        tabIndex={-1}
        aria-hidden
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
              className="mt-1 border-t border-line px-2 pb-1.5 pt-2.5"
              onSubmit={(e) => {
                e.preventDefault();
                if (!valid) return;
                close();
                setIdentifier('');
                void importByIdentifier(valid);
              }}
            >
              <label htmlFor="library-import-id" className="flex items-center gap-2 text-xs font-medium text-ink-2">
                <Link2 className="size-3.5 text-ink-3" />
                {t('library.importIdPlaceholder')}
              </label>
              <div className="mt-1.5 flex items-center gap-1.5">
                <input
                  id="library-import-id"
                  autoFocus
                  spellCheck={false}
                  value={identifier}
                  onChange={(e) => setIdentifier(e.target.value)}
                  placeholder="10.1145/3292500"
                  aria-invalid={Boolean(identifier.trim()) && !valid}
                  className={FIELD}
                />
                <Button type="submit" variant="primary" disabled={!valid}>
                  {t('library.importBtn')}
                </Button>
              </div>
            </form>
          </>
        )}
      </Popover>
    </div>
  );
};

type SortKey = 'added' | 'year' | 'title';
const SORT_STORE = 'folia_library_sort';

const byTitle = (a: Paper, b: Paper) => a.title.localeCompare(b.title, undefined, { sensitivity: 'base' });
const SORTS: Record<SortKey, (a: Paper, b: Paper) => number> = {
  added: (a, b) => b.created_at.localeCompare(a.created_at),
  year: (a, b) => (b.year || 0) - (a.year || 0) || byTitle(a, b),
  title: byTitle,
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
    openDiscover,
    notify,
    alerts,
    libraryTab,
    openLibraryTab,
  } = useFoliaStore();

  const [railOpen, setRailOpen] = useState(false);
  const [sort, setSort] = useState<SortKey>(() => (localStorage.getItem(SORT_STORE) as SortKey | null) || 'added');
  const [query, setQuery] = useState('');
  const [scopeAll, setScopeAll] = useState(false);
  const [hits, setHits] = useState<{ query: string; items: SearchHit[] } | null>(null);
  const [searching, setSearching] = useState(false);
  const searchSeq = useRef(0);

  const project = projects.find((p) => p.id === activeProjectId) || null;
  const group = groups.find((g) => g.id === activeGroupId) || null;
  const identifier = detectIdentifier(query);

  const visible = useMemo(() => {
    const words = identifier ? [] : searchable(query.trim()).split(/\s+/).filter(Boolean);
    const matching = papers.filter((p) => {
      if (activeGroupId && !p.group_ids.includes(activeGroupId)) return false;
      if (statusFilter !== 'all' && p.status !== statusFilter) return false;
      const hay = `${p.title} ${p.authors.join(' ')} ${p.venue} ${p.year ?? ''} ${p.quick_notes}`;
      return !words.length || words.every((w) => searchable(hay).includes(w));
    });
    return matching.sort(SORTS[sort] || SORTS.added);
  }, [papers, activeGroupId, statusFilter, query, identifier, sort]);

  // A choice in the floating rail shows its result.
  useEffect(() => setRailOpen(false), [activeProjectId, activeGroupId, statusFilter]);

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

  const waiting = loading && !papers.length;
  const empty = !waiting && papers.length === 0;
  const tab = project ? libraryTab : 'papers';
  const projectAlerts = useMemo(() => alerts.filter((a) => a.project_id === activeProjectId), [alerts, activeProjectId]);

  return (
    <div className="relative flex min-h-0 flex-1">
      {railOpen && (
        <div
          aria-hidden
          className="fade-in absolute inset-0 z-panel bg-scrim md:hidden"
          onClick={() => setRailOpen(false)}
        />
      )}
      <LibraryRail open={railOpen} onClose={() => setRailOpen(false)} />

      <main aria-busy={waiting} className="min-w-0 flex-1 overflow-y-auto">
        <div className="mx-auto max-w-5xl px-5 pb-24 pt-6 sm:px-8 md:pt-9 lg:px-12">
          <Button
            variant="outline"
            size="sm"
            icon={<PanelLeft className="size-3.5" />}
            className="mb-4 md:hidden"
            aria-expanded={railOpen}
            onClick={() => setRailOpen(true)}
          >
            {t('library.projectsAndTopics')}
          </Button>
          <PageHeader title={project?.name || t('app.library')} actions={empty || tab !== 'papers' ? undefined : <AddPaper />}>
            {project?.description}
          </PageHeader>

          {project && !waiting && (
            <Segmented<LibraryTab>
              className="mt-5"
              label={t('library.tabsLabel')}
              value={tab}
              onChange={(next) => openLibraryTab(next)}
              options={TABS.map((id) => ({ id, label: t(`library.tabs.${id}`) }))}
            />
          )}

          {project && tab !== 'papers' && (
            <ErrorBoundary resetKey={tab} fallback={<ErrorNotice className="mt-6" title={t('app.viewFailed')} />}>
              <Suspense fallback={<SkeletonPapers className="mt-4" />}>
                {tab === 'review' ? (
                  <ReviewLogView key={project.id} project={project} />
                ) : (
                  <TablesView key={project.id} project={project} />
                )}
              </Suspense>
            </ErrorBoundary>
          )}

          {tab === 'papers' && (
            <>
              <PaperAlerts alerts={projectAlerts} showTitle className="mt-5" />

              <form
                onSubmit={submit}
                className="focus-ring mt-5 flex h-11 items-center gap-2.5 rounded-lg border border-line-control/70 bg-elevated pl-3.5 pr-1.5 transition-[border-color,box-shadow]"
              >
                {searching ? <Spinner className="shrink-0" /> : <Search className="size-4 shrink-0 text-ink-3" />}
                <input
                  data-view-search
                  value={query}
                  onChange={(e) => {
                    setQuery(e.target.value);
                    if (!e.target.value.trim()) clearSearch();
                  }}
                  onKeyDown={(e) => e.key === 'Escape' && clearSearch()}
                  placeholder={t('library.omnibar')}
                  aria-label={t('library.omnibar')}
                  className="h-full min-w-0 flex-1 truncate bg-transparent text-sm"
                />
                {identifier ? (
                  <Button type="submit" variant="primary">
                    {t('library.importPaper')}
                  </Button>
                ) : (
                  <>
                    {!query && <Kbd className="mr-1.5 hidden sm:inline-flex">/</Kbd>}
                    {query.trim() && hits?.query !== query.trim() && !searching && (
                      <Button type="submit" size="sm" className="hidden sm:inline-flex">
                        {t('library.searchInside')}
                        <Kbd>↵</Kbd>
                      </Button>
                    )}
                    {query && (
                      <IconButton label={t('library.clearSearch')} onClick={clearSearch}>
                        <X className="size-3.5" />
                      </IconButton>
                    )}
                    {projects.length > 1 && (query || hits) && (
                      <select
                        aria-label={t('library.scopeHint')}
                        value={scopeAll ? 'all' : 'project'}
                        onChange={(e) => {
                          const all = e.target.value === 'all';
                          setScopeAll(all);
                          if (hits) void runSearch(all);
                        }}
                        className="h-7 shrink-0 rounded-md bg-hover pl-2 text-xs text-ink-2"
                      >
                        <option value="project">{t('library.scopeProject')}</option>
                        <option value="all">{t('library.scopeWorkspace')}</option>
                      </select>
                    )}
                  </>
                )}
              </form>

              {hits && (
                <section className="mt-6">
                  <div className="flex items-baseline justify-between gap-4 border-b border-line pb-2.5">
                    <h2 role="status" className="text-[13px] font-medium">
                      {t('library.passages', { count: hits.items.length, query: hits.query })}
                    </h2>
                    <Button variant="link" className="text-[13px]" onClick={clearSearch}>
                      {t('library.clearSearch')}
                    </Button>
                  </div>
                  {hits.items.length === 0 && <p className="py-6 text-sm text-ink-2">{t('library.noPassages')}</p>}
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

              {!hits && papers.length > 0 && (
                <div className="mt-5 flex min-h-7 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line pb-2 text-[13px] text-ink-2">
                  <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
                    <span role="status" className="tabular-nums">
                      {filtered && visible.length !== papers.length
                        ? t('library.showing', { shown: visible.length, total: papers.length })
                        : t('library.paperCount', { count: papers.length })}
                    </span>
                    {(group || statusFilter !== 'all') && (
                      <Button
                        variant="link"
                        className="text-[13px]"
                        onClick={() => {
                          setActiveGroupId(null);
                          setStatusFilter('all');
                        }}
                      >
                        {t('library.clearFilters')}
                      </Button>
                    )}
                  </div>
                  <label className="flex items-center gap-1.5">
                    <span className="text-ink-3">{t('library.sortBy')}</span>
                    <select
                      value={sort}
                      onChange={(e) => {
                        const next = e.target.value as SortKey;
                        setSort(next);
                        localStorage.setItem(SORT_STORE, next);
                      }}
                      className="h-7 rounded-md bg-transparent pl-1.5 font-medium text-ink hover:bg-hover"
                    >
                      <option value="added">{t('library.sort.added')}</option>
                      <option value="year">{t('library.sort.year')}</option>
                      <option value="title">{t('library.sort.title')}</option>
                    </select>
                  </label>
                </div>
              )}

              {!hits && (
                <section>
                  {waiting ? (
                    <SkeletonPapers className="mt-4" />
                  ) : empty ? (
                    backendOnline && (
                      <EmptyState
                        title={project ? t('library.emptyTitle') : t('library.noProject')}
                        actions={
                          <>
                            {project && <AddPaper />}
                            <Button
                              variant="outline"
                              icon={<Compass className="size-3.5" />}
                              onClick={() => openDiscover()}
                            >
                              {t('library.findInDiscover')}
                            </Button>
                          </>
                        }
                      >
                        {project && t('library.emptyDesc')}
                      </EmptyState>
                    )
                  ) : visible.length === 0 ? (
                    <p className="py-6 text-sm text-ink-2">
                      {query.trim() ? t('library.noTitleMatch') : t('library.noFilterMatch')}
                    </p>
                  ) : (
                    visible.map((paper) => <PaperRow key={paper.id} paper={paper} />)
                  )}
                </section>
              )}
            </>
          )}
        </div>
      </main>
    </div>
  );
};
