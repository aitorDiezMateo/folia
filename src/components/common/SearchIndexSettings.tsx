import React, { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Download } from 'lucide-react';
import { api } from '../../services/api';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { SearchIndexStatus } from '../../types/folia';
import { EmbeddingModelSelect } from './ModelSelect';
import { FIELD } from './field';
import { Button } from './ui';

export interface EmbeddingChoice {
  provider: string;
  model: string;
}

const POLL_MS = 1500;

/** The model that finds passages by meaning, whether it is ready, and how far the library has got. */
export const SearchIndexSettings: React.FC<{
  value: EmbeddingChoice;
  saved: EmbeddingChoice;
  /** Embedding models of the providers that are not built in. */
  models: Record<string, string[]>;
  onChange: (next: EmbeddingChoice) => void;
}> = ({ value, saved, models, onChange }) => {
  const { t, i18n } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const [status, setStatus] = useState<SearchIndexStatus | null>(null);

  const load = useCallback(() => api.getSearchIndex().then(setStatus).catch(() => {}), []);
  useEffect(() => void load(), [load]);

  const working = Boolean(
    status && (status.download.running || (status.ready && status.vectors_done < status.vectors_total))
  );
  useEffect(() => {
    if (!working) return;
    const timer = setTimeout(() => void load(), POLL_MS);
    return () => clearTimeout(timer);
  }, [working, status, load]);

  const localModels = status?.models || [];
  const chosen = value.provider === 'local' ? localModels.find((m) => m.id === value.model) : undefined;
  const changed = value.provider !== saved.provider || value.model !== saved.model;

  const changeProvider = (provider: string) => {
    const list = provider === 'local' ? localModels.map((m) => m.id) : models[provider] || [];
    onChange({ provider, model: list.includes(value.model) || !list.length ? value.model : list[0] });
  };

  const download = async (model: string) => {
    try {
      setStatus(await api.downloadSearchModel(model));
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const percent = (part: number, whole: number) =>
    (whole ? part / whole : 0).toLocaleString(i18n.language, { style: 'percent' });
  const size = (bytes: number) =>
    Math.round(bytes / 1e6).toLocaleString(i18n.language, { style: 'unit', unit: 'megabyte' });

  const progress = (done: number, total: number, text: string) => (
    <div className="w-full max-w-sm">
      <p className="tabular-nums">{text}</p>
      <div
        role="progressbar"
        aria-label={text}
        aria-valuemin={0}
        aria-valuemax={total}
        aria-valuenow={done}
        className="mt-1.5 h-1 overflow-hidden rounded-full bg-active"
      >
        <div
          className="h-full origin-left bg-accent-solid transition-transform"
          style={{ transform: `scaleX(${total ? done / total : 0})` }}
        />
      </div>
    </div>
  );

  const state = (() => {
    if (!status) return null;
    if (value.provider === 'none') return t('settings.search.off');
    const { running, model, done_bytes, total_bytes, error } = status.download;
    if (chosen && running && model === chosen.id) {
      return progress(
        done_bytes,
        total_bytes,
        t('settings.search.downloading', { percent: percent(done_bytes, total_bytes) })
      );
    }
    if (chosen && !chosen.installed) {
      return (
        <>
          <span className="min-w-0 flex-[1_1_16rem]">
            {error && model === chosen.id ? (
              <span className="text-bad">{t('settings.search.downloadFailed', { error })}</span>
            ) : (
              t('settings.search.notInstalled')
            )}
          </span>
          <Button
            variant="outline"
            size="sm"
            icon={<Download className="size-3.5" />}
            disabled={running}
            onClick={() => void download(chosen.id)}
          >
            {t('settings.search.download', { size: size(chosen.size_bytes) })}
          </Button>
        </>
      );
    }
    if (changed) return t('settings.search.afterSave');
    if (status.reason === 'missing_api_key') return <span className="text-warn">{t('settings.search.missingKey')}</span>;
    if (status.last_error) {
      return <span className="text-bad">{t('settings.search.failed', { error: status.last_error })}</span>;
    }
    if (!status.ready) return t('settings.search.notInstalled');
    if (status.vectors_done < status.vectors_total) {
      return progress(
        status.vectors_done,
        status.vectors_total,
        t('settings.search.building', {
          done: status.vectors_done.toLocaleString(i18n.language),
          total: status.vectors_total.toLocaleString(i18n.language),
        })
      );
    }
    return (
      <span className="flex items-center gap-1.5">
        <Check className="size-3.5 shrink-0 text-ok" aria-hidden />
        {t('settings.search.ready')}
      </span>
    );
  })();

  return (
    <div className="py-3.5">
      <div className="text-[13px] font-medium">{t('settings.embeddings')}</div>
      <p className="mt-0.5 max-w-[68ch] text-xs leading-relaxed text-ink-2">{t('settings.embeddingsHint')}</p>
      <div className="mt-2.5 grid gap-x-2.5 gap-y-3 sm:grid-cols-2">
        <div className="min-w-0">
          <div aria-hidden className="mb-1 text-xs text-ink-2">
            {t('settings.engine')}
          </div>
          <select
            aria-label={`${t('settings.embeddings')}: ${t('settings.engine')}`}
            value={value.provider}
            onChange={(e) => changeProvider(e.target.value)}
            className={FIELD}
          >
            <option value="local">{t('settings.search.local')}</option>
            <option value="ollama">Ollama</option>
            <option value="openai">OpenAI</option>
            <option value="none">{t('settings.search.none')}</option>
          </select>
        </div>
        {value.provider !== 'none' && (
          <div className="min-w-0">
            <div aria-hidden className="mb-1 text-xs text-ink-2">
              {t('settings.model')}
            </div>
            {value.provider === 'local' ? (
              <select
                aria-label={`${t('settings.embeddings')}: ${t('settings.model')}`}
                value={value.model}
                onChange={(e) => onChange({ ...value, model: e.target.value })}
                className={FIELD}
              >
                {!chosen && <option value={value.model}>{value.model}</option>}
                {localModels.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </select>
            ) : (
              <EmbeddingModelSelect
                label={`${t('settings.embeddings')}: ${t('settings.model')}`}
                value={value.model}
                disabled={false}
                models={models[value.provider] || []}
                onChange={(model) => onChange({ ...value, model })}
              />
            )}
          </div>
        )}
      </div>
      <div
        aria-live="polite"
        className="mt-2.5 flex min-h-7 flex-wrap items-center gap-x-4 gap-y-2 text-xs leading-relaxed text-ink-2"
      >
        {state}
      </div>
    </div>
  );
};
