import React, { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Copy, Download } from 'lucide-react';
import { api } from '../../services/api';
import { saveFile } from '../../services/download';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { McpClientApp, McpInfo } from '../../types/folia';
import { Button, ErrorNotice, Segmented, SkeletonLines } from './ui';

/** The agent apps of this computer, each with the button that connects it to Folia. */
export const AgentApps: React.FC<{ info: McpInfo | null }> = ({ info }) => {
  const { t } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const [apps, setApps] = useState<McpClientApp[] | null>(null);
  const [failed, setFailed] = useState('');
  const [busy, setBusy] = useState<string | null>(null);
  /** The app that was just changed: it reads its list of servers when it starts. */
  const [restart, setRestart] = useState<McpClientApp | null>(null);
  const [transport, setTransport] = useState<'stdio' | 'http'>('stdio');
  const [copied, setCopied] = useState(false);

  const load = useCallback(() => {
    setFailed('');
    api
      .listMcpClients()
      .then((res) => setApps(res.clients))
      .catch((err) => setFailed(err?.message || ' '));
  }, []);
  useEffect(load, [load]);

  const change = async (app: McpClientApp, connect: boolean) => {
    setBusy(app.id);
    try {
      const next = await (connect ? api.connectMcpClient(app.id) : api.disconnectMcpClient(app.id));
      setApps((list) => (list || []).map((a) => (a.id === next.id ? next : a)));
      setRestart(connect ? next : null);
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    } finally {
      setBusy(null);
    }
  };

  const downloadExtension = async () => {
    setBusy('extension');
    try {
      saveFile('folia.mcpb', await api.downloadMcpBundle());
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    } finally {
      setBusy(null);
    }
  };

  const snippet = JSON.stringify(
    transport === 'http' ? info?.http_config_snippet : info?.config_snippet,
    null,
    2
  );
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(snippet);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      notify(t('app.copyFailed'), 'error');
    }
  };

  const present = (apps || []).filter((a) => a.status !== 'not_installed');
  const missing = (apps || []).filter((a) => a.status === 'not_installed');

  return (
    <section>
      <h3 className="text-[13px] font-medium">{t('settings.apps.title')}</h3>
      <p className="mt-0.5 max-w-[64ch] text-xs leading-relaxed text-ink-2">{t('settings.apps.hint')}</p>

      {info?.problem && <ErrorNotice className="mt-3" title={t('settings.apps.problem')} message={info.problem} />}
      {failed && (
        <ErrorNotice
          className="mt-3"
          title={t('settings.apps.failed')}
          message={failed.trim()}
          action={
            <Button size="sm" variant="outline" onClick={load}>
              {t('app.retry')}
            </Button>
          }
        />
      )}
      {!apps && !failed && <SkeletonLines lines={3} className="py-4" />}

      {present.length > 0 && (
        <ul className="mt-1.5 divide-y divide-line">
          {present.map((app) => (
            <li key={app.id} className="py-2.5">
              <div className="flex min-h-8 items-center gap-3">
                <span className="min-w-0 flex-1 truncate text-[13px]" data-tip={app.file}>
                  {app.name}
                </span>
                {app.status === 'connected' && (
                  <>
                    <span className="flex items-center gap-1.5 text-xs text-ink-2">
                      <Check className="size-3.5 text-ok" aria-hidden />
                      {t('settings.apps.connected')}
                    </span>
                    <Button
                      size="sm"
                      busy={busy === app.id}
                      aria-label={`${t('settings.apps.disconnect')}: ${app.name}`}
                      onClick={() => void change(app, false)}
                    >
                      {t('settings.apps.disconnect')}
                    </Button>
                  </>
                )}
                {app.status !== 'connected' && !app.problem && (
                  <Button
                    size="sm"
                    variant="outline"
                    busy={busy === app.id}
                    aria-label={`${t(`settings.apps.${app.status === 'outdated' ? 'update' : 'connect'}`)}: ${app.name}`}
                    onClick={() => void change(app, true)}
                  >
                    {t(`settings.apps.${app.status === 'outdated' ? 'update' : 'connect'}`)}
                  </Button>
                )}
              </div>
              {app.status === 'outdated' && !app.problem && (
                <p className="max-w-[60ch] text-xs leading-relaxed text-warn">{t('settings.apps.outdated')}</p>
              )}
              {app.problem && (
                <p className="max-w-[60ch] break-words text-xs leading-relaxed text-warn">{app.problem}</p>
              )}
              {restart?.id === app.id && (
                <p role="status" className="fade-in text-xs leading-relaxed text-ink-2">
                  {t('settings.apps.restart', { name: app.name })}
                </p>
              )}
            </li>
          ))}
        </ul>
      )}
      {apps && !present.length && <p className="py-3 text-[13px] text-ink-2">{t('settings.apps.none')}</p>}
      {missing.length > 0 && present.length > 0 && (
        <p className="mt-1 text-xs text-ink-3">
          {t('settings.apps.notInstalled', { names: missing.map((a) => a.name).join(', ') })}
        </p>
      )}

      {info && !info.problem && (
        <details className="mt-3 text-[13px]">
          <summary className="w-fit cursor-pointer rounded-sm font-medium text-ink-2 hover:text-ink">
            {t('settings.apps.other')}
          </summary>
          <div className="mt-3 space-y-3">
            {info.has_extension && (
              <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
                <p className="min-w-0 flex-[1_1_16rem] text-xs leading-relaxed text-ink-2">
                  {t('settings.apps.extensionHint')}
                </p>
                <Button
                  size="sm"
                  variant="outline"
                  icon={<Download className="size-3.5" />}
                  busy={busy === 'extension'}
                  onClick={() => void downloadExtension()}
                >
                  folia.mcpb
                </Button>
              </div>
            )}
            <div className="flex flex-wrap items-center justify-between gap-x-4 gap-y-2">
              <p className="min-w-0 flex-[1_1_16rem] text-xs leading-relaxed text-ink-2">
                {t(transport === 'http' ? 'settings.apps.byAddressHint' : 'settings.apps.byHandHint')}
              </p>
              <Segmented<'stdio' | 'http'>
                label={t('settings.mcpTransport')}
                value={transport}
                onChange={setTransport}
                options={[
                  { id: 'stdio', label: 'stdio' },
                  { id: 'http', label: 'HTTP' },
                ]}
              />
            </div>
            <pre
              tabIndex={0}
              role="region"
              aria-label={t('settings.mcpConfig')}
              className="overflow-x-auto rounded-lg bg-rail p-4 font-mono text-xs leading-relaxed"
            >
              {snippet}
            </pre>
            <Button
              size="sm"
              variant="outline"
              icon={copied ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />}
              onClick={() => void copy()}
            >
              {copied ? t('app.copied') : t('settings.copyJson')}
            </Button>
            <p className="text-xs text-ink-3">
              {t('settings.mcpCounts', {
                tools: info.tools.length,
                resources: info.resources.length,
                prompts: info.prompts.length,
              })}
            </p>
          </div>
        </details>
      )}
    </section>
  );
};
