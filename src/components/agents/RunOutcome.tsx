import React from 'react';
import { useTranslation } from 'react-i18next';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { AgentRun } from '../../types/folia';
import { MarkdownRenderer } from '../common/MarkdownRenderer';
import { Button } from '../common/ui';

const list = (value: unknown): Array<Record<string, any>> =>
  Array.isArray(value) ? value.filter((item) => item && typeof item === 'object') : [];

const VERDICT_TONE: Record<string, string> = {
  supported: 'text-ok',
  partially_supported: 'text-warn',
  contradicted: 'text-bad',
  insufficient_evidence: 'text-ink-2',
};

const SHOWN = 6;

/** What a finished run produced, in words. The raw answer stays one click away for whoever needs it. */
export const RunOutcome: React.FC<{ run: AgentRun }> = ({ run }) => {
  const { t } = useTranslation();
  const papersById = useFoliaStore((s) => s.allPapersById);
  const openPaperTab = useFoliaStore((s) => s.openPaperTab);
  const openStudioArtifact = useFoliaStore((s) => s.openStudioArtifact);
  const projects = useFoliaStore((s) => s.projects);
  const activeProjectId = useFoliaStore((s) => s.activeProjectId);
  const selectProject = useFoliaStore((s) => s.selectProject);
  const openLibraryTab = useFoliaStore((s) => s.openLibraryTab);

  // A run paused for approval keeps what it found in the checkpoint, which is what the reader is approving.
  const result = Object.keys(run.result || {}).length ? run.result : run.checkpoint || {};
  if (!Object.keys(result).length) return null;

  const candidates = list(result.candidates || result.new_candidates);
  // Runs from before version 2 kept `evidence` and a verdict; now they return passages and leave the verdict to you.
  const passages = [
    ...list(result.passages),
    ...list(result.evidence).map((item) => ({
      paper_id: item.paper_id,
      paper_title: item.paper_title,
      quote: item.verbatim_excerpt,
      page: item.page_number,
    })),
  ] as Array<Record<string, any>>;
  const table = result.table_id && result.markdown ? result : null;
  const tableProject = table ? projects.find((p) => p.id === table.project_id) : undefined;
  const errors = list(result.errors);
  const imported: string[] = Array.isArray(result.imported_paper_ids) ? result.imported_paper_ids : [];
  const synthesis = String(result.sota?.synthesis || result.synthesis || '');
  const artifactId = String(result.artifact?.id || result.artifact_id || '');
  const summary = String(result.algorithm_name ? result.summary || '' : '');

  const openTable = async () => {
    if (!table || !tableProject) return;
    if (tableProject.id !== activeProjectId) await selectProject(tableProject.id);
    openLibraryTab('tables', table.table_id);
  };

  const openArtifact = () => {
    openPaperTab(run.paper_id);
    openStudioArtifact(artifactId);
  };

  return (
    <div className="space-y-4 text-[13px] leading-relaxed">
      {result.verdict && (
        <div>
          <p className={`text-sm font-semibold ${VERDICT_TONE[result.verdict] || 'text-ink'}`}>
            {t(`agents.verdict.${result.verdict}`, { defaultValue: String(result.verdict) })}
          </p>
          {result.reasoning && <p className="mt-1 max-w-[72ch] text-ink-2">{result.reasoning}</p>}
        </div>
      )}

      {result.algorithm_name && (
        <div>
          <p className="text-sm font-semibold">{result.algorithm_name}</p>
          {summary && <p className="mt-1 max-w-[72ch] text-ink-2">{summary}</p>}
        </div>
      )}

      {passages.length > 0 && (
        <section>
          <h3 className="text-xs font-medium text-ink-2">{t('agents.outcome.evidence')}</h3>
          <ul className="mt-2 space-y-3">
            {passages.slice(0, SHOWN).map((item, i) => (
              <li key={i}>
                <p className="line-clamp-4 max-w-[72ch] font-serif text-[14.5px] text-ink">{item.quote}</p>
                {item.warning && <p className="mt-0.5 max-w-[72ch] text-xs text-warn">{item.warning}</p>}
                <Button
                  variant="link"
                  size="sm"
                  className="mt-0.5 max-w-full"
                  disabled={!papersById[item.paper_id]}
                  onClick={() => openPaperTab(item.paper_id, item.page || undefined)}
                >
                  <span className="truncate">{item.paper_title}</span>
                  {item.page && (
                    <span className="shrink-0 tabular-nums">{t('agents.outcome.page', { page: item.page })}</span>
                  )}
                </Button>
              </li>
            ))}
          </ul>
        </section>
      )}

      {Array.isArray(result.passages) && passages.length === 0 && (
        <p className="text-ink-2">{t('agents.outcome.noPassages')}</p>
      )}

      {table && (
        <section>
          <MarkdownRenderer content={String(table.markdown)} className="!max-w-none !text-[13px] !leading-normal" />
          {tableProject && (
            <Button variant="outline" size="sm" className="mt-3" onClick={() => void openTable()}>
              {t('agents.outcome.openTable')}
            </Button>
          )}
        </section>
      )}

      {candidates.length > 0 && (
        <section>
          <h3 className="text-xs font-medium text-ink-2">
            {t('agents.outcome.candidates', { count: result.candidate_count || candidates.length })}
          </h3>
          <ul className="mt-1.5 space-y-1">
            {candidates.slice(0, SHOWN).map((item, i) => (
              <li key={item.identifier || item.doi || i} className="flex items-baseline gap-3">
                <span className="w-9 shrink-0 text-xs tabular-nums text-ink-3">{item.year || ''}</span>
                <span className="min-w-0">
                  {item.title}
                  {item.in_library && <span className="ml-2 text-xs text-ok">{t('agents.outcome.inLibrary')}</span>}
                </span>
              </li>
            ))}
          </ul>
          {candidates.length > SHOWN && (
            <p className="mt-1.5 text-xs text-ink-3">
              {t('agents.outcome.more', { count: candidates.length - SHOWN })}
            </p>
          )}
        </section>
      )}

      {imported.length > 0 && (
        <section>
          <h3 className="text-xs font-medium text-ink-2">{t('agents.outcome.imported', { count: imported.length })}</h3>
          <ul className="mt-1">
            {imported.map(
              (id) =>
                papersById[id] && (
                  <li key={id}>
                    <Button variant="link" className="max-w-full" onClick={() => openPaperTab(id)}>
                      <span className="truncate">{papersById[id].title}</span>
                    </Button>
                  </li>
                )
            )}
          </ul>
        </section>
      )}

      {synthesis && <MarkdownRenderer content={synthesis} className="!max-w-[78ch] !text-[14.5px] !leading-[1.7]" />}

      {errors.length > 0 && (
        <section>
          <h3 className="text-xs font-medium text-bad">{t('agents.outcome.skipped', { count: errors.length })}</h3>
          <ul className="mt-1 space-y-0.5 text-xs text-ink-2">
            {errors.map((item, i) => (
              <li key={i} className="break-words">
                {item.identifier}: {item.error}
              </li>
            ))}
          </ul>
        </section>
      )}

      {artifactId && run.paper_id && papersById[run.paper_id] && (
        <Button variant="outline" size="sm" onClick={openArtifact}>
          {t('agents.outcome.openArtifact')}
        </Button>
      )}

      <details className="group/raw text-xs">
        <summary className="w-fit cursor-pointer rounded-sm text-ink-2 hover:text-ink">{t('agents.outcome.raw')}</summary>
        <pre
          tabIndex={0}
          aria-label={t('agents.outcome.raw')}
          className="mt-2 max-h-72 overflow-auto rounded-md bg-rail p-3 font-mono text-[11.5px] leading-relaxed"
        >
          {JSON.stringify(result, null, 2)}
        </pre>
      </details>
    </div>
  );
};
