import React, { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Copy, RefreshCw } from 'lucide-react';
import { api, shareInflight } from '../../services/api';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { SotaMatrixData } from '../../types/folia';
import { MarkdownRenderer } from './MarkdownRenderer';
import { Button, ErrorNotice, Modal, Segmented, SkeletonLines } from './ui';

type MatrixTab = 'table' | 'markdown' | 'latex';

const SotaMatrix: React.FC = () => {
  const { t } = useTranslation();
  const { setSotaModalOpen, activeProjectId, activeGroupId, projects, groups, settings, uiLanguage, notify } =
    useFoliaStore();
  const [data, setData] = useState<SotaMatrixData | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(true);
  const [tab, setTab] = useState<MatrixTab>('table');
  const [copied, setCopied] = useState(false);
  const language = settings.ai_language || uiLanguage;

  const load = useCallback(async () => {
    if (!activeProjectId) return;
    setLoading(true);
    setError('');
    try {
      setData(
        await shareInflight(`sota|${activeProjectId}|${activeGroupId}|${language}`, () =>
          api.generateSotaMatrix(activeProjectId, { group_id: activeGroupId, language })
        )
      );
    } catch (err: any) {
      setError(err?.message || t('app.requestFailed'));
    } finally {
      setLoading(false);
    }
  }, [activeProjectId, activeGroupId, language, t]);

  useEffect(() => {
    void load();
  }, [load]);

  const copySource = async () => {
    if (!data) return;
    try {
      await navigator.clipboard.writeText(tab === 'latex' ? data.latex_table : data.markdown_table);
      setCopied(true);
      setTimeout(() => setCopied(false), 1600);
    } catch {
      notify(t('app.copyFailed'), 'error');
    }
  };

  const scopeName =
    groups.find((g) => g.id === activeGroupId)?.name || projects.find((p) => p.id === activeProjectId)?.name;

  return (
    <Modal
      className="max-w-5xl"
      title={t('sota.title')}
      subtitle={scopeName}
      closeLabel={t('app.close')}
      onClose={() => setSotaModalOpen(false)}
      actions={
        !error && (
          <Button size="sm" icon={<RefreshCw className="size-3.5" />} busy={loading} onClick={() => void load()}>
            {t('reader.regenerate')}
          </Button>
        )
      }
    >
      {data && !loading && !error && (
        <div className="flex shrink-0 items-center justify-between gap-3 border-b border-line px-5 pb-3">
          <Segmented<MatrixTab>
            label={t('sota.title')}
            value={tab}
            onChange={setTab}
            options={[
              { id: 'table', label: t('sota.table') },
              { id: 'markdown', label: 'Markdown' },
              { id: 'latex', label: 'LaTeX' },
            ]}
          />
          <Button
            size="sm"
            icon={copied ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />}
            onClick={() => void copySource()}
          >
            {copied ? t('app.copied') : t('sota.copyAs', { format: tab === 'latex' ? 'LaTeX' : 'Markdown' })}
          </Button>
        </div>
      )}
      <div className="min-h-0 flex-1 overflow-y-auto px-5 pb-7">
        {loading ? (
          <div className="space-y-6 py-4">
            <p role="status" className="text-[13px] text-ink-2">
              {t('sota.loading')}
            </p>
            <SkeletonLines lines={6} />
          </div>
        ) : error ? (
          <ErrorNotice
            className="my-4"
            title={t('sota.failed')}
            message={error}
            action={
              <Button variant="outline" size="sm" onClick={() => void load()}>
                {t('app.retry')}
              </Button>
            }
          />
        ) : data ? (
          <>
            {tab === 'table' ? (
              <div tabIndex={0} role="region" aria-label={t('sota.title')} className="overflow-x-auto">
                <table className="w-full min-w-[720px] border-collapse text-[13px] leading-relaxed">
                  <thead>
                    <tr>
                      {data.columns.map((c, i) => (
                        <th key={i} scope="col" className="border-b border-line-strong py-2.5 pr-5 text-left align-bottom font-semibold">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {data.rows.map((row, r) => (
                      <tr key={r} className="border-b border-line align-top last:border-0">
                        {row.map((cell, c) => (
                          <td key={c} className={`py-3 pr-5 ${c === 0 ? 'min-w-44 font-medium' : 'text-ink-2'}`}>
                            {cell}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <pre tabIndex={0} className="mt-4 overflow-x-auto rounded-lg bg-rail p-4 font-mono text-xs leading-relaxed">
                {tab === 'latex' ? data.latex_table : data.markdown_table}
              </pre>
            )}
            {data.synthesis && (
              <section className="mt-7 border-t border-line-strong pt-5">
                <h3 className="mb-1.5 text-sm font-semibold">{t('sota.takeaway')}</h3>
                <MarkdownRenderer content={data.synthesis} className="!max-w-[78ch] !text-[14.5px] !leading-[1.7]" />
              </section>
            )}
          </>
        ) : null}
      </div>
    </Modal>
  );
};

export const SotaMatrixModal: React.FC = () => {
  const open = useFoliaStore((s) => s.sotaModalOpen);
  return open ? <SotaMatrix /> : null;
};
