import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ArrowLeft, Plus, Quote, Sparkles, Square } from 'lucide-react';
import { api } from '../../services/api';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type {
  ExtractionCell,
  ExtractionColumn,
  ExtractionRow,
  ExtractionTable,
  ExtractionTableSummary,
  Project,
} from '../../types/folia';
import { FIELD } from '../common/field';
import {
  Button,
  ConfirmDelete,
  EmptyState,
  ErrorNotice,
  Field,
  PageChip,
  Popover,
  SkeletonLines,
  SkeletonPapers,
} from '../common/ui';
import { When } from '../common/When';
import { ExportMenu } from './ExportMenu';

const MAX_PAPERS = 60;
const MAX_COLUMNS = 12;

type Rejection = { paper_id: string; column?: string; why: string; reason?: string };

/* ---------- One cell ---------- */

const CellEditor: React.FC<{
  cell?: ExtractionCell;
  label: string;
  onSave: (value: string, quote: string) => Promise<string>;
  onClose: () => void;
}> = ({ cell, label, onSave, onClose }) => {
  const { t } = useTranslation();
  const form = useRef<HTMLFormElement>(null);

  // The editor is wider than its column, so in the last one it opens past the edge of the table.
  useEffect(() => {
    form.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, []);

  const [value, setValue] = useState(cell?.value || '');
  const [quote, setQuote] = useState(cell?.quote || '');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const save = async (nextValue: string, nextQuote: string) => {
    setBusy(true);
    const problem = await onSave(nextValue, nextQuote);
    setBusy(false);
    if (problem) setError(problem);
    else onClose();
  };

  return (
    <form
      ref={form}
      className="fade-in w-72 space-y-2.5"
      onKeyDown={(e) => {
        if (e.key !== 'Escape') return;
        e.stopPropagation();
        onClose();
      }}
      onSubmit={(e) => {
        e.preventDefault();
        if (value.trim()) void save(value.trim(), quote.trim());
      }}
    >
      <Field label={label}>
        {(props) => (
          <textarea
            {...props}
            autoFocus
            rows={2}
            maxLength={1000}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            className={`${FIELD} field-sizing-content h-auto max-h-40 resize-none py-1.5 leading-relaxed`}
          />
        )}
      </Field>
      <Field label={t('tables.quote')} hint={t('tables.quoteHint')} error={error}>
        {(props) => (
          <textarea
            {...props}
            rows={2}
            maxLength={2000}
            value={quote}
            onChange={(e) => {
              setQuote(e.target.value);
              setError('');
            }}
            className={`${FIELD} field-sizing-content h-auto max-h-40 resize-none py-1.5 leading-relaxed`}
          />
        )}
      </Field>
      <div className="flex flex-wrap items-center gap-1">
        <Button type="submit" size="sm" variant="outline" busy={busy} disabled={!value.trim()}>
          {t('settings.saveSettings')}
        </Button>
        <Button size="sm" disabled={busy} onClick={() => void save('', '')}>
          {t('tables.notReported')}
        </Button>
        <Button size="sm" disabled={busy} onClick={onClose}>
          {t('library.cancel')}
        </Button>
      </div>
    </form>
  );
};

const Cell: React.FC<{
  row: ExtractionRow;
  column: ExtractionColumn;
  editing: boolean;
  onEdit: (on: boolean) => void;
  onSave: (value: string, quote: string) => Promise<string>;
}> = ({ row, column, editing, onEdit, onSave }) => {
  const { t } = useTranslation();
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const cell = row.cells[column.key];
  const name = `${column.label}, ${row.title}`;
  if (editing) return <CellEditor cell={cell} label={column.label} onSave={onSave} onClose={() => onEdit(false)} />;
  if (!cell) {
    return (
      <button
        type="button"
        aria-label={`${t('tables.addValue')}: ${name}`}
        data-tip={t('tables.addValue')}
        onClick={() => onEdit(true)}
        className="flex size-6 items-center justify-center rounded-md text-ink-3 hover:bg-active hover:text-ink"
      >
        <Plus className="size-3.5" />
      </button>
    );
  }
  const { page } = cell;
  return (
    <div className="max-w-72">
      <button
        type="button"
        aria-label={`${t('tables.editValue')}: ${name}. ${cell.value || t('tables.notReported')}`}
        data-tip={cell.quote ? `“${cell.quote}”` : undefined}
        onClick={() => onEdit(true)}
        className={`line-clamp-6 text-left text-[13px] leading-relaxed hover:text-accent ${cell.value ? 'text-ink' : 'text-ink-3'}`}
      >
        {cell.value || t('tables.notReported')}
      </button>
      {cell.status === 'quoted' && page != null && (
        <span className="-ml-0.5 mt-0.5 inline-flex items-center gap-1 text-ink-3">
          <PageChip onClick={() => openPaperTab(row.paper_id, page)} title={t('tables.openQuote')}>
            {t('reader.pageN', { page })}
          </PageChip>
        </span>
      )}
      {cell.status === 'by_hand' && <p className="mt-0.5 text-xs text-ink-3">{t('tables.byHand')}</p>}
    </div>
  );
};

/* ---------- One table ---------- */

const AddColumn: React.FC<{ full: boolean; onAdd: (label: string, question: string) => Promise<void> }> = ({
  full,
  onAdd,
}) => {
  const { t } = useTranslation();
  const [label, setLabel] = useState('');
  const [question, setQuestion] = useState('');
  return (
    <Popover
      align="right"
      className="w-80 p-3"
      trigger={({ toggle, open }) => (
        <Button
          size="sm"
          variant="outline"
          icon={<Plus className="size-3.5" />}
          aria-expanded={open}
          disabled={full}
          title={full ? t('tables.columnsFull', { count: MAX_COLUMNS }) : undefined}
          onClick={toggle}
        >
          {t('tables.addColumn')}
        </Button>
      )}
    >
      {(close) => (
        <form
          className="space-y-3"
          onSubmit={(e) => {
            e.preventDefault();
            if (!label.trim()) return;
            void onAdd(label.trim(), question.trim());
            setLabel('');
            setQuestion('');
            close();
          }}
        >
          <Field label={t('tables.columnName')}>
            {(props) => (
              <input
                {...props}
                autoFocus
                maxLength={80}
                value={label}
                onChange={(e) => setLabel(e.target.value)}
                className={FIELD}
              />
            )}
          </Field>
          <Field label={t('tables.columnQuestion')} hint={t('tables.columnQuestionHint')}>
            {(props) => (
              <textarea
                {...props}
                rows={2}
                maxLength={400}
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                className={`${FIELD} field-sizing-content h-auto resize-none py-1.5 leading-relaxed`}
              />
            )}
          </Field>
          <Button type="submit" variant="primary" disabled={!label.trim()}>
            {t('tables.addColumn')}
          </Button>
        </form>
      )}
    </Popover>
  );
};

const ChoosePapers: React.FC<{ chosen: string[]; onChange: (ids: string[]) => Promise<void> }> = ({
  chosen,
  onChange,
}) => {
  const { t } = useTranslation();
  const papers = useFoliaStore((s) => s.papers);
  return (
    <Popover
      align="right"
      className="max-h-80 w-80 overflow-y-auto"
      trigger={({ toggle, open }) => (
        <Button size="sm" variant="outline" aria-expanded={open} onClick={toggle}>
          {t('library.paperCount', { count: chosen.length })}
        </Button>
      )}
    >
      {() =>
        papers.map((p) => {
          const on = chosen.includes(p.id);
          // A table keeps at least one paper, and never holds more than its limit.
          const locked = on ? chosen.length === 1 : chosen.length >= MAX_PAPERS;
          return (
            <label
              key={p.id}
              className={`flex items-start gap-2.5 rounded-md px-2 py-1.5 text-[13px] leading-snug ${locked ? 'opacity-45' : 'hover:bg-hover'}`}
            >
              <input
                type="checkbox"
                className="mt-0.5"
                checked={on}
                disabled={locked}
                onChange={() => void onChange(on ? chosen.filter((id) => id !== p.id) : [...chosen, p.id])}
              />
              <span className="line-clamp-2">{p.title}</span>
            </label>
          );
        })
      }
    </Popover>
  );
};

const TableDetail: React.FC<{ tableId: string; onBack: () => void }> = ({ tableId, onBack }) => {
  const { t, i18n } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const setSettingsOpen = useFoliaStore((s) => s.setSettingsOpen);
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const [table, setTable] = useState<ExtractionTable | null>(null);
  const [failed, setFailed] = useState('');
  const [title, setTitle] = useState('');
  const [editing, setEditing] = useState('');
  /** Papers still to read, while a model fills the table. */
  const [filling, setFilling] = useState<{ done: number; total: number } | null>(null);
  const [result, setResult] = useState<{ saved: number; rejected: Rejection[] } | null>(null);
  const [needsProvider, setNeedsProvider] = useState(false);
  const stopped = useRef(false);
  const alive = useRef(true);

  const load = useCallback(async () => {
    setFailed('');
    try {
      const next = await api.getTable(tableId);
      setTable(next);
      setTitle(next.title);
    } catch (err: any) {
      setFailed(err?.message || ' ');
    }
  }, [tableId]);
  useEffect(() => {
    alive.current = true;
    void load();
    return () => {
      alive.current = false;
    };
  }, [load]);

  const why = (rejection: Rejection) => t(`tables.rejected.${rejection.reason}`, { defaultValue: rejection.why });

  const update = async (body: Parameters<typeof api.updateTable>[1]) => {
    try {
      setTable(await api.updateTable(tableId, body));
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  /** Returns what is wrong with the quote, or nothing once it is stored. */
  const saveCell = async (row: ExtractionRow, column: ExtractionColumn, value: string, quote: string) => {
    try {
      const res = await api.putTableCells(tableId, [{ paper_id: row.paper_id, column: column.key, value, quote }]);
      if (res.rejected.length) return why(res.rejected[0]);
      await load();
      return '';
    } catch (err: any) {
      return err?.message || t('app.requestFailed');
    }
  };

  const fill = async () => {
    if (!table) return;
    const todo = table.rows.filter((r) => table.columns.some((c) => !r.cells[c.key]));
    stopped.current = false;
    setResult(null);
    setNeedsProvider(false);
    setFilling({ done: 0, total: todo.length });
    let saved = 0;
    const rejected: Rejection[] = [];
    try {
      // Paper by paper, so the table fills in view and can be stopped halfway.
      for (const [i, row] of todo.entries()) {
        if (stopped.current || !alive.current) break;
        const res = await api.autofillTable(tableId, { paper_id: row.paper_id, language: i18n.language });
        saved += res.saved;
        rejected.push(...res.rejected);
        if (!alive.current) return;
        setTable(res.table);
        setFilling({ done: i + 1, total: todo.length });
      }
      setResult({ saved, rejected });
    } catch (err: any) {
      if (err?.code === 'NO_PROVIDER') setNeedsProvider(true);
      else notify(err?.message || t('app.requestFailed'), 'error');
    } finally {
      if (alive.current) setFilling(null);
    }
  };

  const back = (
    <Button size="sm" icon={<ArrowLeft className="size-3.5" />} className="-ml-2" onClick={onBack}>
      {t('tables.all')}
    </Button>
  );

  if (failed) {
    return (
      <div className="mt-4 space-y-3">
        {back}
        <ErrorNotice
          title={t('tables.failed')}
          message={failed.trim()}
          action={
            <Button size="sm" variant="outline" onClick={() => void load()}>
              {t('app.retry')}
            </Button>
          }
        />
      </div>
    );
  }
  if (!table) return <SkeletonLines lines={6} className="mt-8" />;

  const empty = table.rows.reduce((n, r) => n + table.columns.filter((c) => !r.cells[c.key]).length, 0);
  const reasons = [...new Set((result?.rejected || []).map(why))];

  return (
    <div className="mt-4">
      {back}
      <div className="mt-1 flex flex-wrap items-center justify-between gap-x-4 gap-y-2.5">
        <input
          value={title}
          maxLength={160}
          aria-label={t('tables.name')}
          onChange={(e) => setTitle(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Escape') setTitle(table.title);
            if (e.key === 'Enter' || e.key === 'Escape') e.currentTarget.blur();
          }}
          onBlur={() => {
            if (!title.trim()) setTitle(table.title);
            else if (title.trim() !== table.title) void update({ title: title.trim() });
          }}
          className="-ml-1.5 h-8 min-w-48 flex-1 truncate rounded-md bg-transparent px-1.5 text-[15px] font-semibold hover:bg-hover focus:bg-elevated focus:shadow-[0_0_0_1px_var(--accent)]"
        />
        <div className="flex flex-wrap items-center gap-2">
          <ChoosePapers
            chosen={table.rows.map((r) => r.paper_id)}
            onChange={(ids) => update({ paper_ids: ids })}
          />
          <AddColumn
            full={table.columns.length >= MAX_COLUMNS}
            onAdd={(label, question) => update({ add_columns: [{ label, question }] })}
          />
          <ExportMenu name={table.title} load={(format) => api.exportTable(tableId, format)} />
          {filling ? (
            <Button
              size="sm"
              variant="outline"
              icon={<Square className="size-3" />}
              onClick={() => {
                stopped.current = true;
              }}
            >
              {t('tables.stop')}
            </Button>
          ) : (
            <Button
              size="sm"
              variant="primary"
              icon={<Sparkles className="size-3.5" />}
              disabled={!empty}
              title={t('tables.fillHint')}
              onClick={() => void fill()}
            >
              {t('tables.fill')}
            </Button>
          )}
        </div>
      </div>

      <div role="status" className="mt-2 min-h-5 text-xs leading-relaxed text-ink-2">
        {filling && <span className="tabular-nums">{t('tables.filling', filling)}</span>}
        {result && (
          <span className="fade-in">
            {t('tables.filled', { count: result.saved })}
            {result.rejected.length > 0 &&
              ` ${t('tables.leftEmpty', { count: result.rejected.length })} ${reasons.join(' ')}`}
          </span>
        )}
      </div>
      {needsProvider && (
        <ErrorNotice
          className="mt-1"
          title={t('tables.noProvider')}
          message={t('tables.noProviderHint')}
          action={
            <Button size="sm" variant="outline" onClick={() => setSettingsOpen(true, 'providers')}>
              {t('settings.providers')}
            </Button>
          }
        />
      )}

      <div
        tabIndex={0}
        role="region"
        aria-label={table.title}
        className="mt-2 max-h-[70dvh] overflow-auto border-y border-line"
      >
        <table className="w-full border-separate border-spacing-0 text-left text-[13px]">
          <thead>
            <tr>
              <th
                scope="col"
                className="sticky left-0 top-0 z-[2] min-w-52 border-b border-r border-line bg-canvas py-2 pr-3 text-xs font-medium text-ink-2"
              >
                {t('tables.paper')}
              </th>
              {table.columns.map((c) => (
                <th
                  key={c.key}
                  scope="col"
                  className="group sticky top-0 z-[1] min-w-44 border-b border-line bg-canvas px-3 py-1 text-xs font-medium text-ink-2"
                >
                  <span className="flex min-h-6 items-center justify-between gap-2">
                    <span data-tip={c.question || undefined}>{c.label}</span>
                    {table.columns.length > 1 && (
                      <span className="reveal">
                        <ConfirmDelete
                          label={t('tables.removeColumn', { name: c.label })}
                          confirmLabel={t('library.confirmDelete')}
                          className="size-6"
                          onConfirm={() => void update({ remove_column: c.key })}
                        />
                      </span>
                    )}
                  </span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {table.rows.map((row, i) => {
              const edge = i < table.rows.length - 1 ? 'border-b border-line' : '';
              return (
                <tr key={row.paper_id}>
                  <th
                    scope="row"
                    className={`sticky left-0 z-[1] w-60 min-w-52 border-r border-line bg-canvas py-3 pr-3 align-top font-normal ${edge}`}
                  >
                    <button
                      type="button"
                      onClick={() => openPaperTab(row.paper_id)}
                      className="line-clamp-3 text-left font-medium leading-snug hover:text-accent"
                    >
                      {row.title}
                    </button>
                    <span className="mt-0.5 block text-xs text-ink-3">
                      {[row.authors[0], row.year].filter(Boolean).join(', ')}
                    </span>
                  </th>
                  {table.columns.map((c) => {
                    const id = `${row.paper_id}|${c.key}`;
                    return (
                      <td key={c.key} className={`px-3 py-3 align-top ${edge}`}>
                        <Cell
                          row={row}
                          column={c}
                          editing={editing === id}
                          onEdit={(on) => setEditing(on ? id : '')}
                          onSave={(value, quote) => saveCell(row, c, value, quote)}
                        />
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-2.5 flex max-w-[68ch] items-start gap-2 text-xs leading-relaxed text-ink-3">
        <Quote className="mt-0.5 size-3 shrink-0" aria-hidden />
        {t('tables.legend')}
      </p>
    </div>
  );
};

/* ---------- The tables of a project ---------- */

export const TablesView: React.FC<{ project: Project }> = ({ project }) => {
  const { t, i18n } = useTranslation();
  const papers = useFoliaStore((s) => s.papers);
  const openTableId = useFoliaStore((s) => s.openTableId);
  const openLibraryTab = useFoliaStore((s) => s.openLibraryTab);
  const notify = useFoliaStore((s) => s.notify);
  const [tables, setTables] = useState<ExtractionTableSummary[] | null>(null);
  const [failed, setFailed] = useState('');
  const [creating, setCreating] = useState(false);

  const load = useCallback(async () => {
    setFailed('');
    try {
      setTables(await api.listTables(project.id));
    } catch (err: any) {
      setFailed(err?.message || ' ');
    }
  }, [project.id]);
  useEffect(() => {
    if (!openTableId) void load();
  }, [load, openTableId]);

  if (openTableId) {
    return <TableDetail key={openTableId} tableId={openTableId} onBack={() => openLibraryTab('tables')} />;
  }

  const create = async () => {
    setCreating(true);
    try {
      const table = await api.createTable(project.id, {
        paper_ids: papers.slice(0, MAX_PAPERS).map((p) => p.id),
        language: i18n.language,
      });
      openLibraryTab('tables', table.id);
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    } finally {
      setCreating(false);
    }
  };

  const remove = async (id: string) => {
    try {
      await api.deleteTable(id);
      await load();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const newTable = (
    <Button
      variant="primary"
      icon={<Plus className="size-4" />}
      busy={creating}
      disabled={!papers.length}
      onClick={() => void create()}
    >
      {t('tables.new')}
    </Button>
  );

  if (failed) {
    return (
      <ErrorNotice
        className="mt-6"
        title={t('tables.failed')}
        message={failed.trim()}
        action={
          <Button size="sm" variant="outline" onClick={() => void load()}>
            {t('app.retry')}
          </Button>
        }
      />
    );
  }
  if (!tables) return <SkeletonPapers rows={2} className="mt-4" />;
  if (!tables.length) {
    return (
      <EmptyState title={t('tables.emptyTitle')} actions={newTable}>
        {t(papers.length ? 'tables.emptyDesc' : 'tables.emptyNoPapers')}
      </EmptyState>
    );
  }

  return (
    <div className="mt-5">
      <div className="flex items-center justify-between gap-4 border-b border-line pb-3">
        <p className="max-w-[60ch] text-[13px] leading-relaxed text-ink-2">{t('tables.hint')}</p>
        {newTable}
      </div>
      <ul className="divide-y divide-line">
        {tables.map((table) => (
          <li key={table.id} className="group flex items-start justify-between gap-4 py-4">
            <div className="min-w-0">
              <button
                type="button"
                onClick={() => openLibraryTab('tables', table.id)}
                className="text-left text-sm font-semibold hover:text-accent"
              >
                {table.title}
              </button>
              <p className="mt-0.5 truncate text-[13px] text-ink-2">{table.columns.join(', ')}</p>
              <p className="mt-0.5 flex flex-wrap gap-x-4 text-xs tabular-nums text-ink-3">
                <span>{t('library.paperCount', { count: table.papers })}</span>
                <span>{t('tables.cells', { filled: table.filled, total: table.cells })}</span>
                <When value={table.updated_at} />
                {table.created_by !== 'human' && (
                  <span>{t('agents.addedBy', { actor: table.created_by.replace(/^agent:/, '') })}</span>
                )}
              </p>
            </div>
            <span className="reveal">
              <ConfirmDelete
                label={t('tables.delete', { name: table.title })}
                confirmLabel={t('library.confirmDelete')}
                onConfirm={() => void remove(table.id)}
              />
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
};
