import React from 'react';
import { useTranslation } from 'react-i18next';
import { canWrite, modelLabel } from '../../services/paper';
import { formatRate } from '../../services/usage';
import type { ProviderCatalogEntry, ProviderModelOption } from '../../types/folia';
import { FIELD } from './field';

const LOCAL = new Set(['ollama', 'lmstudio']);

/** Where a provider's list came from: asked just now, or the one that ships with Folia. */
export const CatalogSource: React.FC<{ entry?: ProviderCatalogEntry }> = ({ entry }) => {
  const { t } = useTranslation();
  if (!entry?.models.length || entry.source === 'offline') return null;
  const live = entry.source === 'live';
  return (
    <span
      data-tip={entry.error || undefined}
      className="ml-2 inline-flex items-center gap-1.5 text-xs font-normal text-ink-3"
    >
      {live && <span className="size-1.5 rounded-full bg-ok" />}
      {live ? t('settings.liveModels') : t('settings.fallbackList')}
    </span>
  );
};

interface ModelSelectProps {
  label: string;
  /** Provider key, or `auto` when Folia picks the provider and so the model too. */
  provider: string;
  entry?: ProviderCatalogEntry;
  value: string;
  onChange: (model: string) => void;
  /** Always offer "Default for this provider" as a choice. */
  allowDefault?: boolean;
}

export const ModelSelect: React.FC<ModelSelectProps> = ({ label, provider, entry, value, onChange, allowDefault }) => {
  const { t, i18n } = useTranslation();
  const className = `${FIELD} disabled:opacity-45`;

  if (provider === 'auto') {
    return (
      <select aria-label={label} disabled value="" className={className}>
        <option value="">{t('settings.auto')}</option>
      </select>
    );
  }

  const models = (entry?.models || []).filter((m) => !LOCAL.has(provider) || canWrite(m.id));
  const price = (m: ProviderModelOption): string => {
    if (provider.startsWith('cli_')) return t('settings.planIncluded');
    if (m.free || LOCAL.has(provider)) return t('settings.localFree');
    // Some lists carry no price; showing $0 would be wrong.
    if (!m.input_per_mtok && !m.output_per_mtok) return '';
    return t('settings.perMillion', {
      input: formatRate(m.input_per_mtok, i18n.language),
      output: formatRate(m.output_per_mtok, i18n.language),
    });
  };
  const nothingDetected = LOCAL.has(provider) && !models.length && !value && !allowDefault;

  return (
    <select
      aria-label={label}
      value={value}
      disabled={nothingDetected}
      onChange={(e) => onChange(e.target.value)}
      className={className}
    >
      {nothingDetected ? (
        <option value="" disabled>
          {t('settings.noLocalModels')}
        </option>
      ) : (
        (allowDefault || !value) && <option value="">{t('settings.modelDefault')}</option>
      )}
      {value && !models.some((m) => m.id === value) && <option value={value}>{modelLabel(provider, value)}</option>}
      {models.map((m) => (
        <option key={m.id} value={m.id}>
          {[m.label && m.label !== m.id ? m.label : modelLabel(provider, m.id), price(m)].filter(Boolean).join(' · ')}
        </option>
      ))}
    </select>
  );
};

export const EmbeddingModelSelect: React.FC<{
  label: string;
  value: string;
  models: string[];
  disabled: boolean;
  onChange: (model: string) => void;
}> = ({ label, value, models, disabled, onChange }) => {
  const { t } = useTranslation();
  return (
    <select
      aria-label={label}
      value={value}
      disabled={disabled}
      onChange={(e) => onChange(e.target.value)}
      className={`${FIELD} disabled:opacity-45`}
    >
      {!value && <option value="">{t('settings.modelDefault')}</option>}
      {value && !models.includes(value) && <option value={value}>{value}</option>}
      {models.map((m) => (
        <option key={m} value={m}>
          {m}
        </option>
      ))}
    </select>
  );
};
