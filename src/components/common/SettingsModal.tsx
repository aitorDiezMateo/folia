import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Cpu, Gauge, Globe, Plug, RefreshCw, Route, SlidersHorizontal } from 'lucide-react';
import { api } from '../../services/api';
import { canWrite } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { LanguageCode, ProviderModelsCatalog, SettingsTab, ThemeMode, TokenBudgetMode } from '../../types/folia';
import { CatalogSource, EmbeddingModelSelect, ModelSelect } from './ModelSelect';
import { Button, Modal, Segmented, Switch } from './ui';
import { FIELD } from './field';
import { McpAgentsSettings } from './McpAgentsSettings';
import { UsagePanel } from './UsagePanel';

const CLOUD_PROVIDERS = [
  { key: 'anthropic', label: 'Anthropic' },
  { key: 'openai', label: 'OpenAI' },
  { key: 'gemini', label: 'Google Gemini' },
];

const LOCAL_PROVIDERS = [
  { key: 'ollama', label: 'Ollama', url: 'http://127.0.0.1:11434' },
  { key: 'lmstudio', label: 'LM Studio', url: 'http://127.0.0.1:1234/v1' },
];

/** Two controls side by side with their names above. The controls carry their own accessible names. */
const Pair: React.FC<{ labels: [string, string]; children: [React.ReactNode, React.ReactNode] }> = ({ labels, children }) => (
  <div className="mt-2.5 grid gap-x-2.5 gap-y-3 sm:grid-cols-2">
    {children.map((control, i) => (
      <div key={labels[i]} className="min-w-0">
        <div aria-hidden className="mb-1 text-xs text-ink-2">
          {labels[i]}
        </div>
        {control}
      </div>
    ))}
  </div>
);

const Row: React.FC<{ label: string; hint?: string; children: React.ReactNode }> = ({ label, hint, children }) => (
  <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2.5 border-b border-line py-3.5 last:border-0">
    <div className="min-w-0 flex-[1_1_13rem]">
      <div className="text-[13px] font-medium">{label}</div>
      {hint && <div className="mt-0.5 text-xs leading-relaxed text-ink-2">{hint}</div>}
    </div>
    <div className="flex max-w-full items-center gap-2">{children}</div>
  </div>
);

const BUDGET_MODES: TokenBudgetMode[] = ['eco', 'balanced', 'auto'];

const BudgetModeRow: React.FC<{ value: TokenBudgetMode; onChange: (mode: TokenBudgetMode) => void }> = ({
  value,
  onChange,
}) => {
  const { t } = useTranslation();
  return (
    <div className="border-b border-line py-3.5">
      <div className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2.5">
        <div className="text-[13px] font-medium">{t('settings.budgetMode')}</div>
        <Segmented<TokenBudgetMode>
          label={t('settings.budgetMode')}
          value={value}
          onChange={onChange}
          options={BUDGET_MODES.map((mode) => ({
            id: mode,
            label: t(`settings.budgetModes.${mode}.title`),
            title: t(`settings.budgetModes.${mode}.desc`),
          }))}
        />
      </div>
      <p className="mt-1.5 text-xs leading-relaxed text-ink-2">{t(`settings.budgetModes.${value}.desc`)}</p>
    </div>
  );
};

const MonthlyBudgetRow: React.FC<{ value: number; onChange: (usd: number) => void }> = ({ value, onChange }) => {
  const { t } = useTranslation();
  // The typed text is kept as it is, so "0.5" can be entered although 0 means no limit.
  const [text, setText] = useState(value > 0 ? String(value) : '');
  return (
    <Row label={t('settings.monthlyBudget')} hint={t('settings.monthlyBudgetHint')}>
      <div className="w-28">
        <input
          type="number"
          min={0}
          step="any"
          inputMode="decimal"
          aria-label={t('settings.monthlyBudget')}
          value={text}
          placeholder={t('settings.noBudgetLimit')}
          onChange={(e) => {
            setText(e.target.value);
            onChange(Math.max(0, Number(e.target.value) || 0));
          }}
          className={`${FIELD} text-right tabular-nums`}
        />
      </div>
    </Row>
  );
};

/** Newer sidecars send keys as "••••••••AbCd", older ones in full. Either way only the tail is ever shown. */
const keyTail = (key: string): string => (key.startsWith('••••') ? key.replace(/^•+/, '') : key.slice(-4));

/** `has_api_key` is computed by the backend; everything else, masked keys included, goes back untouched. */
const withoutDerivedFields = (draft: Record<string, any>): Record<string, any> => ({
  ...draft,
  ...(draft.providers && {
    providers: Object.fromEntries(
      Object.entries<Record<string, any>>(draft.providers).map(([name, cfg]) => {
        const rest = { ...cfg };
        delete rest.has_api_key;
        return [name, rest];
      })
    ),
  }),
  ...(draft.academic_search && {
    academic_search: Object.fromEntries(
      Object.entries<any>(draft.academic_search).map(([key, value]) => {
        if (value && typeof value === 'object' && !Array.isArray(value)) {
          const rest = { ...value };
          delete rest.has_api_key;
          return [key, rest];
        }
        return [key, value];
      })
    ),
  }),
});

/** `value` equals `saved` until the key is replaced or cleared, and an unedited key is sent back as it came. */
const ApiKeyField: React.FC<{ value: string; saved: string; hasKey: boolean; onChange: (v: string) => void }> = ({
  value,
  saved,
  hasKey,
  onChange,
}) => {
  const { t } = useTranslation();
  const [mode, setMode] = useState<'idle' | 'replace' | 'clear'>('idle');

  if (hasKey && value === saved && mode === 'idle') {
    const tail = keyTail(saved);
    return (
      <div className="flex h-8 min-w-0 items-center gap-2.5">
        <span className="mr-auto flex min-w-0 items-center gap-1.5 text-xs text-ink-2">
          <Check className="size-3.5 shrink-0 text-ok" />
          <span className="truncate">{t('settings.keySaved')}</span>
          {tail && <span className="shrink-0 whitespace-nowrap font-mono text-[11.5px]">(••••{tail})</span>}
        </span>
        <Button variant="link" className="text-xs" onClick={() => setMode('replace')}>
          {t('settings.replaceKey')}
        </Button>
        <Button
          variant="link"
          className="text-xs text-ink-2 hover:enabled:text-bad"
          onClick={() => {
            setMode('clear');
            onChange('');
          }}
        >
          {t('settings.clearKey')}
        </Button>
      </div>
    );
  }
  return (
    <input
      type="password"
      autoFocus={mode !== 'idle'}
      autoComplete="off"
      value={value === saved ? '' : value}
      // Backing out of a replacement keeps the stored key; only Clear removes it.
      onChange={(e) => onChange(e.target.value || (mode === 'clear' ? '' : saved))}
      onBlur={() => {
        if (value === saved) setMode('idle');
      }}
      placeholder={hasKey && mode === 'clear' ? t('settings.keyCleared') : t('settings.apiKey')}
      aria-label={t('settings.apiKey')}
      className={FIELD}
    />
  );
};

const SettingsPanel: React.FC = () => {
  const { t } = useTranslation();
  const { setSettingsOpen, settingsTab: tab, settings, saveSettings, theme, uiLanguage, notify } = useFoliaStore();
  const setTab = (next: SettingsTab) => useFoliaStore.setState({ settingsTab: next });
  const [draft, setDraft] = useState<Record<string, any>>(() => structuredClone(settings || {}));
  const [detected, setDetected] = useState<Record<string, any> | null>(null);
  const [detecting, setDetecting] = useState(false);
  const [saving, setSaving] = useState(false);
  const [mcpInfo, setMcpInfo] = useState<Record<string, any> | null>(null);

  const [catalog, setCatalog] = useState<ProviderModelsCatalog | null>(null);
  const [refreshing, setRefreshing] = useState(false);
  // Only the latest request may write, so a slow first load cannot replace a refreshed list.
  const catalogTurn = useRef(0);

  /** False when the lists could not be read; whatever was shown stays. */
  const loadCatalog = useCallback(async (refresh: boolean): Promise<boolean> => {
    const turn = ++catalogTurn.current;
    setRefreshing(true);
    try {
      const res = await api.listProviderModels(refresh);
      if (turn === catalogTurn.current) setCatalog(res);
      return true;
    } catch {
      return false;
    } finally {
      if (turn === catalogTurn.current) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    api.getMcpInfo().then(setMcpInfo).catch(() => {});
    void loadCatalog(false);
  }, [loadCatalog]);

  const refreshModels = async () => {
    if (!(await loadCatalog(true))) notify(t('settings.refreshModelsFailed'), 'error');
  };

  const providers = draft.providers || {};
  const routing = draft.routing || {};
  const academic = draft.academic_search || {};
  const embeddings = draft.embeddings || { provider: 'local_hash', model: 'nomic-embed-text' };

  const patch = (next: Record<string, any>) => setDraft((d) => ({ ...d, ...next }));
  const updateProvider = (key: string, next: Record<string, any>) =>
    setDraft((d) => ({ ...d, providers: { ...d.providers, [key]: { ...d.providers?.[key], ...next } } }));
  const updateRoute = (profile: string, next: Record<string, any>) =>
    setDraft((d) => ({ ...d, routing: { ...d.routing, [profile]: { ...d.routing?.[profile], ...next } } }));
  const updateAcademic = (next: Record<string, any>) =>
    setDraft((d) => ({ ...d, academic_search: { ...d.academic_search, ...next } }));
  const updateAcademicSource = (source: 'openalex' | 'semantic_scholar', next: Record<string, any>) =>
    setDraft((d) => ({
      ...d,
      academic_search: {
        ...d.academic_search,
        [source]: { ...d.academic_search?.[source], ...next },
      },
    }));

  const handleDetect = async () => {
    setDetecting(true);
    try {
      const res = await api.detectProviders();
      setDetected(res);
      for (const { key } of LOCAL_PROVIDERS) {
        const first = res[key]?.online && (res[key].models || []).find(canWrite);
        if (first && !providers[key]?.default_model) updateProvider(key, { default_model: first });
      }
      void loadCatalog(true);
    } catch {
      notify(t('settings.detectFailed'), 'error');
    } finally {
      setDetecting(false);
    }
  };

  /** A local server that is running or switched on, and the model it would use for quick work. */
  const localFast = (() => {
    const options = LOCAL_PROVIDERS.map((p) => {
      const info = detected?.[p.key];
      const preferred: string = providers[p.key]?.default_model || '';
      const models: string[] = (info?.models || []).filter(canWrite);
      const model = models.find((m) => m === preferred || m === `${preferred}:latest`) || models[0];
      return { ...p, info, model, preferred };
    });
    const online = options.find((o) => o.info?.online && o.model);
    if (online) return online;
    // Not checked yet: trust a provider the reader has already switched on.
    const configured = options.find((o) => !o.info && providers[o.key]?.enabled);
    return configured ? { ...configured, model: configured.preferred } : null;
  })();

  const routeFastLocally = () => {
    if (!localFast) return;
    const { key, url, info, model } = localFast;
    updateProvider(key, { enabled: true, base_url: providers[key]?.base_url || info?.base_url || url });
    updateRoute('fast', { provider: key, model: model || '' });
  };

  const changeRouteProvider = (profile: string, provider: string) => {
    const model = routing[profile]?.model || '';
    const known = catalog?.providers[provider]?.models.some((m) => m.id === model);
    updateRoute(profile, { provider, model: known ? model : '' });
  };

  const changeEmbeddingProvider = (provider: string) => {
    const models = catalog?.embedding_models[provider] || [];
    const keep = provider === 'local_hash' || !models.length || models.includes(embeddings.model);
    patch({ embeddings: { ...embeddings, provider, model: keep ? embeddings.model : models[0] } });
  };

  const handleSave = async () => {
    setSaving(true);
    try {
      await saveSettings(withoutDerivedFields(draft));
      // The dialog closes, so this only renews the sidecar's lists with the new keys and addresses.
      void api.listProviderModels(true).catch(() => {});
      setSettingsOpen(false);
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
      setSaving(false);
    }
  };

  const localStatus = (key: string): string | null => {
    const info = detected?.[key];
    if (!info) return null;
    if (info.online) return t('settings.online', { count: info.models?.length || 0 });
    return t('settings.offline');
  };

  const tabs: Array<{ id: SettingsTab; label: string; icon: React.ReactNode }> = [
    { id: 'general', label: t('settings.general'), icon: <SlidersHorizontal className="size-4" /> },
    { id: 'providers', label: t('settings.providers'), icon: <Cpu className="size-4" /> },
    { id: 'routing', label: t('settings.routing'), icon: <Route className="size-4" /> },
    { id: 'academic', label: t('settings.academic'), icon: <Globe className="size-4" /> },
    { id: 'usage', label: t('settings.usage'), icon: <Gauge className="size-4" /> },
    { id: 'mcp', label: t('settings.mcp'), icon: <Plug className="size-4" /> },
  ];

  const budgetRow = (
    <BudgetModeRow
      value={draft.token_budget_mode || 'balanced'}
      onChange={(mode) => patch({ token_budget_mode: mode })}
    />
  );
  const fastProvider = LOCAL_PROVIDERS.find((p) => p.key === routing.fast?.provider);
  const fastIsLocal = Boolean(fastProvider && providers[fastProvider.key]?.enabled);

  return (
    <Modal
      className="h-[640px] max-w-3xl"
      title={t('settings.title')}
      closeLabel={t('app.close')}
      onClose={() => setSettingsOpen(false)}
      footer={
        <>
          <Button onClick={() => setSettingsOpen(false)}>{t('library.cancel')}</Button>
          <Button variant="primary" busy={saving} onClick={() => void handleSave()}>
            {t('settings.saveSettings')}
          </Button>
        </>
      }
    >
      <div className="flex min-h-0 flex-1 flex-col border-t border-line sm:flex-row">
        <nav
          aria-label={t('settings.title')}
          className="no-scrollbar flex shrink-0 gap-0.5 overflow-x-auto border-b border-line p-2 sm:w-48 sm:flex-col sm:border-b-0 sm:border-r"
        >
          {tabs.map((tb) => (
            <button
              key={tb.id}
              type="button"
              aria-current={tab === tb.id || undefined}
              onClick={() => setTab(tb.id)}
              className={`flex shrink-0 items-center gap-2.5 whitespace-nowrap rounded-md px-2.5 py-1.5 text-left text-[13px] transition-colors ${
                tab === tb.id ? 'bg-active font-medium text-ink' : 'text-ink-2 hover:bg-hover hover:text-ink'
              }`}
            >
              {tb.icon}
              {tb.label}
            </button>
          ))}
        </nav>

        <div key={tab} className="fade-in min-h-0 min-w-0 flex-1 overflow-y-auto px-5 py-3 sm:px-6">
          {tab === 'general' && (
            <>
              <Row label={t('settings.theme')}>
                <Segmented<ThemeMode>
                  label={t('settings.theme')}
                  value={draft.theme || theme}
                  onChange={(mode) => patch({ theme: mode })}
                  options={[
                    { id: 'light', label: t('settings.themeLight') },
                    { id: 'dark', label: t('settings.themeDark') },
                    { id: 'system', label: t('settings.themeSystem') },
                  ]}
                />
              </Row>
              <Row label={t('settings.uiLanguage')}>
                <Segmented<LanguageCode>
                  label={t('settings.uiLanguage')}
                  value={draft.ui_language || uiLanguage}
                  onChange={(code) => patch({ ui_language: code })}
                  options={[
                    { id: 'en', label: 'English' },
                    { id: 'es', label: 'Español' },
                  ]}
                />
              </Row>
              <Row label={t('settings.aiLanguage')} hint={t('settings.aiLanguageHint')}>
                <Segmented<LanguageCode>
                  label={t('settings.aiLanguage')}
                  value={draft.ai_language || 'en'}
                  onChange={(code) => patch({ ai_language: code })}
                  options={[
                    { id: 'en', label: 'English' },
                    { id: 'es', label: 'Español' },
                  ]}
                />
              </Row>
              <Row label={t('settings.preserveTerms')} hint={t('settings.preserveTermsHint')}>
                <Switch
                  label={t('settings.preserveTerms')}
                  checked={Boolean(draft.preserve_english_terms ?? true)}
                  onChange={(v) => patch({ preserve_english_terms: v })}
                />
              </Row>
              {budgetRow}
              <div className="py-3.5">
                <div className="text-[13px] font-medium">{t('settings.embeddings')}</div>
                <div className="mt-0.5 text-xs text-ink-2">{t('settings.embeddingsHint')}</div>
                <Pair labels={[t('settings.engine'), t('settings.model')]}>
                  <select
                    aria-label={t('settings.embeddings')}
                    value={embeddings.provider}
                    onChange={(e) => changeEmbeddingProvider(e.target.value)}
                    className={FIELD}
                  >
                    <option value="local_hash">{t('settings.embeddingsLocal')}</option>
                    <option value="ollama">Ollama</option>
                    <option value="openai">OpenAI</option>
                  </select>
                  <EmbeddingModelSelect
                    label={t('settings.model')}
                    value={embeddings.model || ''}
                    disabled={embeddings.provider === 'local_hash'}
                    models={catalog?.embedding_models[embeddings.provider] || []}
                    onChange={(model) => patch({ embeddings: { ...embeddings, model } })}
                  />
                </Pair>
              </div>
            </>
          )}

          {tab === 'providers' && (
            <>
              <div className="flex items-center justify-between gap-6 border-b border-line pb-2">
                <p className="text-xs text-ink-2">{t('settings.liveModelsHint')}</p>
                <Button
                  icon={<RefreshCw className="size-3.5" />}
                  busy={refreshing}
                  size="sm"
                  onClick={() => void refreshModels()}
                >
                  {t('settings.refreshModels')}
                </Button>
              </div>
              {CLOUD_PROVIDERS.map((p) => {
                const cfg = providers[p.key] || {};
                return (
                  <section key={p.key} className="border-b border-line py-3.5">
                    <div className="flex items-center justify-between">
                      <h3 className="text-[13px] font-medium">
                        {p.label}
                        <CatalogSource entry={catalog?.providers[p.key]} />
                      </h3>
                      <Switch
                        label={p.label}
                        checked={Boolean(cfg.enabled)}
                        onChange={(v) => updateProvider(p.key, { enabled: v })}
                      />
                    </div>
                    <Pair labels={[t('settings.apiKey'), t('settings.model')]}>
                      <ApiKeyField
                        value={cfg.api_key || ''}
                        saved={settings.providers?.[p.key]?.api_key || ''}
                        hasKey={Boolean(
                          settings.providers?.[p.key]?.has_api_key ?? settings.providers?.[p.key]?.api_key
                        )}
                        onChange={(v) => updateProvider(p.key, { api_key: v, ...(v ? { enabled: true } : {}) })}
                      />
                      <ModelSelect
                        label={`${p.label} ${t('settings.model')}`}
                        provider={p.key}
                        entry={catalog?.providers[p.key]}
                        value={cfg.default_model || ''}
                        onChange={(model) => updateProvider(p.key, { default_model: model })}
                      />
                    </Pair>
                  </section>
                );
              })}

              <div className="flex items-center justify-between pt-5">
                <h3 className="text-[13px] font-medium">{t('settings.onThisMachine')}</h3>
                <Button
                  icon={<RefreshCw className="size-3.5" />}
                  busy={detecting}
                  size="sm"
                  onClick={() => void handleDetect()}
                >
                  {t('settings.detectLocal')}
                </Button>
              </div>
              {LOCAL_PROVIDERS.map((p) => {
                const cfg = providers[p.key] || {};
                const status = localStatus(p.key);
                return (
                  <section key={p.key} className="border-b border-line py-3.5">
                    <div className="flex items-center justify-between">
                      <h3 className="text-[13px] font-medium">
                        {p.label}
                        {status && <span className="ml-2 text-xs font-normal text-ink-2">{status}</span>}
                        <CatalogSource entry={catalog?.providers[p.key]} />
                      </h3>
                      <Switch
                        label={p.label}
                        checked={Boolean(cfg.enabled)}
                        onChange={(v) => updateProvider(p.key, { enabled: v })}
                      />
                    </div>
                    <Pair labels={[t('settings.address'), t('settings.model')]}>
                      <input
                        aria-label={`${p.label} URL`}
                        value={cfg.base_url ?? p.url}
                        onChange={(e) => updateProvider(p.key, { base_url: e.target.value })}
                        className={FIELD}
                      />
                      <ModelSelect
                        label={`${p.label} ${t('settings.model')}`}
                        provider={p.key}
                        entry={catalog?.providers[p.key]}
                        value={cfg.default_model || ''}
                        onChange={(model) => updateProvider(p.key, { default_model: model })}
                      />
                    </Pair>
                  </section>
                );
              })}
              {(['cli_claude', 'cli_gemini'] as const).map((key) => {
                const found = detected?.[key]?.available;
                return (
                  <Row
                    key={key}
                    label={key === 'cli_claude' ? 'Claude Code CLI' : 'Gemini CLI'}
                    hint={
                      detected ? (found ? t('settings.cliFound') : t('settings.cliMissing')) : t('settings.cliHint')
                    }
                  >
                    <Switch
                      label={key === 'cli_claude' ? 'Claude Code CLI' : 'Gemini CLI'}
                      checked={Boolean(providers[key]?.enabled)}
                      onChange={(v) => updateProvider(key, { enabled: v })}
                    />
                  </Row>
                );
              })}
            </>
          )}

          {tab === 'routing' && (
            <>
              <p className="max-w-[60ch] py-2 text-[13px] leading-relaxed text-ink-2">{t('settings.routingHint')}</p>
              <section className="border-y border-line py-3.5">
                <h3 className="text-[13px] font-medium">{t('settings.hybridLocalFast.title')}</h3>
                <p className="mt-0.5 max-w-[68ch] text-xs leading-relaxed text-ink-2">
                  {t('settings.hybridLocalFast.desc')}
                </p>
                <div className="mt-2.5 flex min-h-5 items-center gap-3 text-xs text-ink-2" aria-live="polite">
                  {fastIsLocal ? (
                    <span className="flex min-w-0 items-center gap-1.5">
                      <Check className="size-3.5 shrink-0 text-ok" />
                      <span className="truncate">
                        {t('settings.hybridLocalFast.active', {
                          model: [fastProvider?.label, routing.fast?.model].filter(Boolean).join(' · '),
                        })}
                      </span>
                    </span>
                  ) : localFast ? (
                    <>
                      <Button variant="link" className="text-xs" onClick={routeFastLocally}>
                        {t('settings.hybridLocalFast.use')}
                      </Button>
                      <span className="truncate text-ink-3">
                        {[localFast.label, localFast.model].filter(Boolean).join(' · ')}
                      </span>
                    </>
                  ) : (
                    <>
                      <Button
                        variant="link"
                        className="text-xs"
                        icon={<RefreshCw className="size-3.5" />}
                        busy={detecting}
                        onClick={() => void handleDetect()}
                      >
                        {t('settings.hybridLocalFast.detect')}
                      </Button>
                      {detected && !detecting && (
                        <span className="text-ink-3">{t('settings.hybridLocalFast.notFound')}</span>
                      )}
                    </>
                  )}
                </div>
              </section>
              {(['fast', 'balanced', 'frontier'] as const).map((profile) => (
                <section key={profile} className="border-b border-line py-3.5 last:border-0">
                  <h3 className="text-[13px] font-medium">{t(`settings.profiles.${profile}.title`)}</h3>
                  <p className="mt-0.5 text-xs text-ink-2">{t(`settings.profiles.${profile}.desc`)}</p>
                  <Pair labels={[t('settings.provider'), t('settings.model')]}>
                    <select
                      aria-label={`${t(`settings.profiles.${profile}.title`)}: ${t('settings.provider')}`}
                      value={routing[profile]?.provider || 'auto'}
                      onChange={(e) => changeRouteProvider(profile, e.target.value)}
                      className={FIELD}
                    >
                      <option value="auto">{t('settings.auto')}</option>
                      <option value="anthropic">Anthropic</option>
                      <option value="openai">OpenAI</option>
                      <option value="gemini">Google Gemini</option>
                      <option value="ollama">Ollama</option>
                      <option value="lmstudio">LM Studio</option>
                      <option value="cli_claude">Claude Code CLI</option>
                      <option value="cli_gemini">Gemini CLI</option>
                    </select>
                    <ModelSelect
                      allowDefault
                      label={`${t(`settings.profiles.${profile}.title`)}: ${t('settings.model')}`}
                      provider={routing[profile]?.provider || 'auto'}
                      entry={catalog?.providers[routing[profile]?.provider]}
                      value={routing[profile]?.model || ''}
                      onChange={(model) => updateRoute(profile, { model })}
                    />
                  </Pair>
                </section>
              ))}
            </>
          )}

          {tab === 'academic' && (
            <>
              <p className="max-w-[62ch] py-2 text-[13px] leading-relaxed text-ink-2">
                {t('settings.academicHint')}
              </p>
              <Row label={t('settings.openalexKey')} hint={t('settings.openalexKeyHint')}>
                <div className="w-72 max-w-full">
                  <ApiKeyField
                    value={academic.openalex?.api_key || ''}
                    saved={settings.academic_search?.openalex?.api_key || ''}
                    hasKey={Boolean(settings.academic_search?.openalex?.has_api_key)}
                    onChange={(v) => updateAcademicSource('openalex', { api_key: v })}
                  />
                </div>
              </Row>
              <Row label={t('settings.s2Key')} hint={t('settings.s2KeyHint')}>
                <div className="w-72 max-w-full">
                  <ApiKeyField
                    value={academic.semantic_scholar?.api_key || ''}
                    saved={settings.academic_search?.semantic_scholar?.api_key || ''}
                    hasKey={Boolean(settings.academic_search?.semantic_scholar?.has_api_key)}
                    onChange={(v) => updateAcademicSource('semantic_scholar', { api_key: v })}
                  />
                </div>
              </Row>
              <Row label={t('settings.crossrefEmail')} hint={t('settings.crossrefEmailHint')}>
                <div className="w-72 max-w-full">
                  <input
                    type="email"
                    autoComplete="off"
                    value={academic.crossref_email || ''}
                    placeholder="name@university.edu"
                    aria-label={t('settings.crossrefEmail')}
                    onChange={(e) => updateAcademic({ crossref_email: e.target.value })}
                    className={FIELD}
                  />
                </div>
              </Row>
              <Row label={t('settings.unpaywall')} hint={t('settings.unpaywallHint')}>
                <Switch
                  label={t('settings.unpaywall')}
                  checked={Boolean(academic.unpaywall_enabled ?? true)}
                  onChange={(v) => updateAcademic({ unpaywall_enabled: v })}
                />
              </Row>
            </>
          )}

          {tab === 'usage' && (
            <>
              {budgetRow}
              <MonthlyBudgetRow
                value={Number(draft.monthly_budget_usd) || 0}
                onChange={(usd) => patch({ monthly_budget_usd: usd })}
              />
              <UsagePanel budget={Number(draft.monthly_budget_usd) || 0} />
            </>
          )}

          {tab === 'mcp' && (
            <McpAgentsSettings
              mcpInfo={mcpInfo}
              agentSecurity={draft.agent_security || {}}
              onChangeSecurity={(next) =>
                setDraft((d) => ({ ...d, agent_security: { ...d.agent_security, ...next } }))
              }
            />
          )}
        </div>
      </div>
    </Modal>
  );
};

export const SettingsModal: React.FC = () => {
  const open = useFoliaStore((s) => s.settingsOpen);
  return open ? <SettingsPanel /> : null;
};
