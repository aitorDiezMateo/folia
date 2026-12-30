import React, { useCallback, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { ChevronDown } from 'lucide-react';
import { api } from '../../services/api';
import { isLocalOutput } from '../../services/paper';
import { currentVersion } from '../../services/studio';
import { NEW_ARTIFACT, useFoliaStore } from '../../stores/useFoliaStore';
import type { LanguageCode, ProjectArtifactKind } from '../../types/folia';
import { ErrorBoundary } from '../common/ErrorBoundary';
import { Button, Kbd, MenuItem, Modal, Popover, SkeletonLines } from '../common/ui';
import { ArtifactBody } from '../copilot/ArtifactBody';
import { ArtifactPills, ExportMenu, JobStatus, NewArtifactButton, VersionSwitcher } from '../copilot/ArtifactControls';
import { RefineBar } from '../copilot/RefineBar';
import { useArtifacts } from '../copilot/useArtifacts';

interface Request {
  kind: ProjectArtifactKind;
  prompt: string;
}

const KINDS: ProjectArtifactKind[] = ['custom_lab', 'table_chart', 'architecture'];

const Composer: React.FC<{ initial: Request | null; onCreate: (request: Request) => void }> = ({ initial, onCreate }) => {
  const { t } = useTranslation();
  const presetPrompt = (k: ProjectArtifactKind) => t(`multiStudio.presets.${k}.prompt`);
  const [kind, setKind] = useState<ProjectArtifactKind>(initial?.kind || 'custom_lab');
  const [prompt, setPrompt] = useState(initial?.prompt ?? presetPrompt('custom_lab'));

  const choose = (next: ProjectArtifactKind) => {
    // Follow the preset until the reader writes something of their own.
    if (!prompt.trim() || prompt === presetPrompt(kind)) setPrompt(presetPrompt(next));
    setKind(next);
  };
  const submit = () => onCreate({ kind, prompt: prompt.trim() });

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      className="mx-auto w-full max-w-3xl px-8 pb-10 pt-8"
    >
      <h3 className="text-lg font-semibold leading-snug">{t('studio.newArtifact')}</h3>
      <p className="mb-4 mt-1 text-sm text-ink-2">{t('multiStudio.composerHint')}</p>
      <div role="radiogroup" aria-label={t('studio.format')} className="border-t border-line">
        {KINDS.map((k) => (
          <button
            key={k}
            type="button"
            role="radio"
            aria-checked={kind === k}
            onClick={() => choose(k)}
            className="group flex w-full items-start gap-3 border-b border-line py-3 text-left"
          >
            <span
              aria-hidden
              className={`mt-[3px] size-3.5 shrink-0 rounded-full transition-[border-width,border-color] ${
                kind === k ? 'border-[4px] border-accent-solid' : 'border border-line-control'
              }`}
            />
            <span className="min-w-0">
              <span className={`text-sm font-medium ${kind === k ? '' : 'group-hover:text-accent'}`}>
                {t(`multiStudio.presets.${k}.title`)}
              </span>
              <span className="mt-0.5 block text-[13px] leading-snug text-ink-2">
                {t(`multiStudio.presets.${k}.desc`)}
              </span>
            </span>
          </button>
        ))}
      </div>
      <label htmlFor="multi-studio-request" className="mb-1.5 mt-5 block text-xs font-medium text-ink-2">
        {t('studio.request')}
      </label>
      <textarea
        id="multi-studio-request"
        rows={3}
        maxLength={8000}
        value={prompt}
        onChange={(e) => setPrompt(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && (e.ctrlKey || e.metaKey) && !e.nativeEvent.isComposing) {
            e.preventDefault();
            submit();
          }
        }}
        placeholder={presetPrompt(kind)}
        className="focus-ring field-sizing-content block max-h-60 min-h-20 w-full resize-none rounded-lg border border-line-control/70 bg-elevated px-3 py-2 text-[15px] leading-relaxed transition-[border-color,box-shadow]"
      />
      <div className="mt-5 flex items-center gap-3">
        <Button type="submit" variant="primary">
          {t('studio.createArtifact')}
        </Button>
        <Kbd>Ctrl ↵</Kbd>
      </div>
    </form>
  );
};

/** Artifacts of one selection of papers. Remounted when the selection changes. */
const Workspace: React.FC<{ projectId: string; groupId: string; lang: LanguageCode; switcher: React.ReactNode }> = ({
  projectId,
  groupId,
  lang,
  switcher,
}) => {
  const { t } = useTranslation();
  const setSettingsOpen = useFoliaStore((s) => s.setSettingsOpen);
  const setMultiPaperStudioOpen = useFoliaStore((s) => s.setMultiPaperStudioOpen);
  const canvasRef = useRef<HTMLDivElement>(null);
  /** Null until the reader picks something: the newest artifact, or the composer if there is none. */
  const [chosen, setChosen] = useState<string | null>(null);
  const [composer, setComposer] = useState<{ initial: Request | null; key: number }>({ initial: null, key: 0 });

  const fetchList = useCallback(() => api.listProjectArtifacts(projectId, groupId), [projectId, groupId]);
  const library = useArtifacts({
    fetchList,
    active: true,
    onBuilt: (jobId, built) => setChosen((current) => (current === jobId ? built.id : current)),
  });

  const view = chosen || (library.loaded ? library.artifacts[0]?.id || NEW_ARTIFACT : null);
  const composing = view === NEW_ARTIFACT;
  const job = library.jobs.find((j) => j.id === view);
  const artifact = library.artifacts.find((a) => a.id === view);
  const data = artifact && currentVersion(artifact)?.data;
  const refining = Boolean(artifact && library.busy.has(artifact.id));

  const create = ({ kind, prompt }: Request) =>
    setChosen(
      library.build({
        kind,
        prompt,
        draft: { kind, prompt },
        run: () => api.createProjectArtifact(projectId, { group_id: groupId, kind, prompt, language: lang }),
      })
    );

  return (
    <div className="@container flex min-h-0 flex-1 flex-col">
      <div className="flex h-10 shrink-0 items-center gap-1 border-b border-line px-4">
        {switcher}
        <span aria-hidden className="mx-1.5 h-4 w-px shrink-0 bg-line-strong" />
        <div
          role="group"
          className="no-scrollbar flex min-w-0 flex-1 gap-0.5 overflow-x-auto overflow-y-hidden pr-7 [mask-image:linear-gradient(to_right,#000_calc(100%-28px),transparent)]"
        >
          <ArtifactPills
            artifacts={library.artifacts}
            jobs={library.jobs}
            activeId={view}
            onSelect={setChosen}
            onDelete={(target) =>
              void library.remove(target).then((done) => {
                if (done) setChosen((current) => (current === target.id ? null : current));
              })
            }
          />
        </div>
        <NewArtifactButton active={composing} onClick={() => setChosen(NEW_ARTIFACT)} />
        {artifact && data && (
          <>
            <VersionSwitcher
              artifact={artifact}
              disabled={refining}
              onSelect={(version) => void library.selectVersion(artifact, version)}
            />
            <ExportMenu kind={artifact.kind} title={artifact.title} data={data} rootRef={canvasRef} />
          </>
        )}
      </div>

      {isLocalOutput(data?.generated_by) && (
        <p className="shrink-0 border-b border-line px-6 py-2 text-[13px] text-ink-2">
          {t('studio.withoutAi')}{' '}
          <button
            type="button"
            className="text-accent hover:underline"
            onClick={() => {
              setMultiPaperStudioOpen(false);
              setSettingsOpen(true);
            }}
          >
            {t('reader.checkProviders')}
          </button>
        </p>
      )}

      <div hidden={!composing} className="min-h-0 flex-1 overflow-y-auto">
        <Composer
          key={composer.key}
          initial={composer.initial}
          onCreate={(request) => {
            create(request);
            setComposer((prev) => ({ initial: null, key: prev.key + 1 }));
          }}
        />
      </div>
      {!composing && (
        <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
          {artifact && data ? (
            <div
              ref={canvasRef}
              key={`${artifact.id}:${artifact.current_version}`}
              className={`min-h-0 flex-1 ${refining ? 'opacity-60' : ''}`}
            >
              <ErrorBoundary
                resetKey={data}
                fallback={<p className="mx-auto max-w-3xl px-8 pt-10 text-sm text-ink-2">{t('visual.failed')}</p>}
              >
                <ArtifactBody
                  kind={artifact.kind}
                  data={data}
                  lang={lang}
                  canAsk={false}
                  onExplore={(prompt) => create({ kind: 'custom_lab', prompt })}
                />
              </ErrorBoundary>
            </div>
          ) : job ? (
            <JobStatus
              job={job}
              onRetry={() => void library.retryJob(job)}
              onEdit={() => {
                const initial: Request = { kind: job.kind as ProjectArtifactKind, prompt: job.prompt };
                setComposer((prev) => ({ initial, key: prev.key + 1 }));
                library.dismissJob(job.id);
                setChosen(NEW_ARTIFACT);
              }}
            />
          ) : (
            <SkeletonLines lines={6} className="mx-auto w-full max-w-3xl px-8 pt-10" />
          )}
        </div>
      )}
      {artifact && data && (
        <RefineBar
          key={artifact.id}
          kind={artifact.kind}
          data={data}
          busy={refining}
          onRefine={(instruction) => library.refine(artifact, instruction, lang)}
        />
      )}
    </div>
  );
};

export const MultiPaperStudioModal: React.FC = () => {
  const { t } = useTranslation();
  const { setMultiPaperStudioOpen, activeProjectId, activeGroupId, projects, groups, papers, settings, uiLanguage } =
    useFoliaStore();
  const usable = groups.filter((g) => g.paper_count > 0);
  const [groupId, setGroupId] = useState(usable.some((g) => g.id === activeGroupId) ? activeGroupId || '' : '');
  const project = projects.find((p) => p.id === activeProjectId);
  const lang: LanguageCode = String(settings.ai_language || uiLanguage).startsWith('es') ? 'es' : 'en';
  const group = usable.find((g) => g.id === groupId);
  if (!project) return null;

  const switcher = (
    <Popover
      className="max-h-80 w-64 overflow-y-auto"
      trigger={({ toggle, open }) => (
        <button
          type="button"
          aria-expanded={open}
          data-tip={t('multiStudio.scope')}
          onClick={toggle}
          className="flex h-7 max-w-52 items-center gap-1 rounded-md px-2 text-[13px] font-medium text-ink hover:bg-hover"
        >
          <span className="truncate">{group?.name || t('multiStudio.allPapers')}</span>
          <ChevronDown className="size-3 shrink-0 text-ink-3" />
        </button>
      )}
    >
      {(close) => (
        <>
          <MenuItem
            selected={!groupId}
            hint={String(papers.length)}
            onClick={() => {
              setGroupId('');
              close();
            }}
          >
            {t('multiStudio.allPapers')}
          </MenuItem>
          {usable.map((g) => (
            <MenuItem
              key={g.id}
              selected={groupId === g.id}
              hint={String(g.paper_count)}
              icon={<span className="size-2 rounded-full" style={{ backgroundColor: g.color }} />}
              onClick={() => {
                setGroupId(g.id);
                close();
              }}
            >
              {g.name}
            </MenuItem>
          ))}
        </>
      )}
    </Popover>
  );

  return (
    <Modal
      className="h-[min(860px,90dvh)] max-h-none w-[min(1200px,94vw)] max-w-none"
      title={t('multiStudio.title')}
      subtitle={project.name}
      closeLabel={t('app.close')}
      onClose={() => setMultiPaperStudioOpen(false)}
    >
      <Workspace key={`${project.id}|${groupId}`} projectId={project.id} groupId={groupId} lang={lang} switcher={switcher} />
    </Modal>
  );
};
