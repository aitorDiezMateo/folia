import React, { useState } from 'react';
import { useTranslation } from 'react-i18next';
import { AlertCircle, Check, ChevronDown, Download, Pin, Plus, Redo2, Undo2, X } from 'lucide-react';
import { exportArtifact, exportFormats, type ExportFormat } from '../../services/exportArtifact';
import { isBackMatter } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { PaperSection, StudioArtifact, StudioArtifactKind } from '../../types/folia';
import { Button, ConfirmDelete, IconButton, MenuItem, Popover, SkeletonLines, Spinner } from '../common/ui';
import { stripTab } from './stripTab';
import type { ArtifactJob } from './useArtifacts';

/** Saved artifacts and running builds, as tabs. */
export const ArtifactPills: React.FC<{
  artifacts: StudioArtifact[];
  jobs: ArtifactJob[];
  activeId: string | null;
  onSelect: (id: string) => void;
  onDelete: (artifact: StudioArtifact) => void;
}> = ({ artifacts, jobs, activeId, onSelect, onDelete }) => {
  const { t } = useTranslation();
  return (
    <>
      {jobs.map((job) => (
        <button
          key={job.id}
          type="button"
          role="tab"
          aria-selected={activeId === job.id}
          title={job.prompt || undefined}
          onClick={() => onSelect(job.id)}
          className={`${stripTab(activeId === job.id)} inline-flex items-center gap-1.5 px-2.5`}
        >
          {job.error ? <AlertCircle className="size-3.5 text-bad" /> : <Spinner className="size-3.5" />}
          {t(`studio.kinds.${job.kind}`)}
        </button>
      ))}
      {artifacts.map((artifact) => {
        const active = activeId === artifact.id;
        const title = artifact.title || t(`studio.kinds.${artifact.kind}`);
        return (
          <div key={artifact.id} className={`${stripTab(active)} group flex items-center pr-0.5`}>
            <button
              type="button"
              role="tab"
              aria-selected={active}
              title={title}
              onClick={() => onSelect(artifact.id)}
              className="flex h-full items-center gap-1.5 pl-2.5"
            >
              <span className="max-w-44 truncate">{title}</span>
              {artifact.versions.length > 1 && (
                <span className="text-[11px] font-normal tabular-nums text-ink-3">v{artifact.current_version}</span>
              )}
            </button>
            <ConfirmDelete
              label={t('studio.deleteArtifact', { title })}
              confirmLabel={t('library.confirmDelete')}
              icon={<X className="size-3" />}
              className="size-5 opacity-0 focus-visible:opacity-100 group-hover:opacity-100"
              onConfirm={() => onDelete(artifact)}
            />
          </div>
        );
      })}
    </>
  );
};

export const NewArtifactButton: React.FC<{ active: boolean; onClick: () => void }> = ({ active, onClick }) => {
  const { t } = useTranslation();
  return (
    <button
      type="button"
      aria-pressed={active}
      title={t('studio.newArtifact')}
      onClick={onClick}
      className={`${stripTab(active)} inline-flex items-center gap-1 px-2 ${active ? '' : '!text-accent'}`}
    >
      <Plus className="size-3.5" />
      {t('studio.new')}
    </button>
  );
};

export const VersionSwitcher: React.FC<{
  artifact: StudioArtifact;
  disabled?: boolean;
  onSelect: (version: number) => void;
}> = ({ artifact, disabled, onSelect }) => {
  const { t } = useTranslation();
  const { versions } = artifact;
  if (versions.length < 2) return null;
  const index = versions.findIndex((v) => v.version === artifact.current_version);
  const at = index === -1 ? versions.length - 1 : index;
  return (
    <div className="flex shrink-0 items-center">
      <IconButton
        label={t('studio.undoVersion')}
        disabled={disabled || at === 0}
        onClick={() => onSelect(versions[at - 1].version)}
      >
        <Undo2 className="size-3.5" />
      </IconButton>
      <Popover
        align="right"
        className="max-h-80 w-72 overflow-y-auto"
        trigger={({ toggle, open }) => (
          <button
            type="button"
            aria-expanded={open}
            title={t('studio.versions')}
            onClick={toggle}
            className="flex h-7 items-center gap-0.5 rounded-md px-1.5 text-xs tabular-nums text-ink-2 hover:bg-hover hover:text-ink"
          >
            v{versions[at].version}
            <ChevronDown className="size-3" />
          </button>
        )}
      >
        {(close) =>
          [...versions].reverse().map((v) => (
            <MenuItem
              key={v.version}
              selected={v.version === versions[at].version}
              disabled={disabled}
              title={v.instruction || undefined}
              hint={`v${v.version}`}
              onClick={() => {
                if (v.version !== versions[at].version) onSelect(v.version);
                close();
              }}
            >
              {(v.version > 1 && v.instruction) || t('studio.originalVersion')}
            </MenuItem>
          ))
        }
      </Popover>
      <IconButton
        label={t('studio.redoVersion')}
        disabled={disabled || at === versions.length - 1}
        onClick={() => onSelect(versions[at + 1].version)}
      >
        <Redo2 className="size-3.5" />
      </IconButton>
    </div>
  );
};

export const PinMenu: React.FC<{
  sections: PaperSection[];
  pinned: boolean;
  onPin: (sectionKey: string) => Promise<void>;
}> = ({ sections, pinned, onPin }) => {
  const { t } = useTranslation();
  const [busy, setBusy] = useState(false);
  const targets = sections.filter((s) => !isBackMatter(s));
  return (
    <Popover
      align="right"
      className="max-h-80 w-72 overflow-y-auto"
      trigger={({ toggle, open }) => (
        <IconButton
          label={pinned ? t('studio.pinned') : t('studio.pin')}
          active={pinned}
          aria-expanded={open}
          disabled={busy || !targets.length}
          onClick={toggle}
        >
          {busy ? <Spinner className="size-3.5" /> : <Pin className={`size-3.5 ${pinned ? 'fill-current' : ''}`} />}
        </IconButton>
      )}
    >
      {(close) => (
        <>
          <p className="px-2 pb-1 pt-1.5 text-xs text-ink-3">{t('studio.pinTo')}</p>
          {targets.map((s) => (
            <MenuItem
              key={s.id}
              title={s.title}
              hint={t('reader.pageN', { page: s.page_start })}
              onClick={() => {
                close();
                setBusy(true);
                void onPin(s.section_key).finally(() => setBusy(false));
              }}
            >
              {s.title}
            </MenuItem>
          ))}
        </>
      )}
    </Popover>
  );
};

export const ExportMenu: React.FC<{
  kind: StudioArtifactKind;
  title: string;
  data: Record<string, any>;
  /** Holds the rendered visual, read when saving it as SVG. */
  rootRef: React.RefObject<HTMLElement | null>;
}> = ({ kind, title, data, rootRef }) => {
  const { t } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const save = (format: ExportFormat) => {
    try {
      exportArtifact({ kind, title, data, format, root: rootRef.current });
    } catch {
      notify(t('studio.exportFailed'), 'error');
    }
  };
  return (
    <Popover
      align="right"
      className="w-56"
      trigger={({ toggle, open }) => (
        <IconButton label={t('studio.export')} aria-expanded={open} onClick={toggle}>
          <Download className="size-3.5" />
        </IconButton>
      )}
    >
      {(close) =>
        exportFormats(kind).map((format) => (
          <MenuItem
            key={format}
            hint={`.${format}`}
            onClick={() => {
              save(format);
              close();
            }}
          >
            {t(`studio.formats.${format}`)}
          </MenuItem>
        ))
      }
    </Popover>
  );
};

/** What the canvas shows while an artifact is built, or when the build failed. */
export const JobStatus: React.FC<{ job: ArtifactJob; onRetry: () => void; onEdit: () => void }> = ({
  job,
  onRetry,
  onEdit,
}) => {
  const { t } = useTranslation();
  return (
    <div className="mx-auto w-full max-w-3xl px-8 pt-10" aria-busy={!job.error}>
      {job.prompt && (
        <p className="mb-6 line-clamp-4 border-l-2 border-line-strong pl-4 text-[13.5px] leading-relaxed text-ink-2">
          {job.prompt}
        </p>
      )}
      {job.error ? (
        <div role="alert">
          <p className="text-sm text-bad">{job.error}</p>
          <div className="mt-3 flex gap-4">
            <Button variant="link" onClick={onRetry}>
              {t('app.retry')}
            </Button>
            <Button variant="link" onClick={onEdit}>
              {t('studio.editRequest')}
            </Button>
          </div>
        </div>
      ) : (
        <div role="status">
          <p className="mb-6 text-sm text-ink-2">{t(`studio.loading.${job.kind}`)}</p>
          <SkeletonLines lines={6} />
        </div>
      )}
    </div>
  );
};

/** One choice among a few, without a box around the group. */
export const Choice: React.FC<{ selected: boolean; onClick: () => void; children: React.ReactNode }> = ({
  selected,
  onClick,
  children,
}) => (
  <button
    type="button"
    aria-pressed={selected}
    onClick={onClick}
    className={`inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[13px] transition-colors ${
      selected ? 'bg-accent-soft font-medium text-accent' : 'text-ink-2 hover:bg-hover hover:text-ink'
    }`}
  >
    {selected && <Check className="size-3.5" />}
    {children}
  </button>
);

