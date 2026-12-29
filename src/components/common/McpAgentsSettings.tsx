import React, { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Copy, KeyRound, Plus, Shield, Trash2 } from 'lucide-react';
import { api } from '../../services/api';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { AgentScope, AgentToken } from '../../types/folia';
import { FIELD } from './field';
import { Button, Segmented } from './ui';

const ALL_SCOPES: AgentScope[] = ['read', 'discover', 'write', 'spend_llm'];

interface Props {
  mcpInfo: Record<string, any> | null;
  agentSecurity: Record<string, any>;
  onChangeSecurity: (patch: Record<string, any>) => void;
}

export const McpAgentsSettings: React.FC<Props> = ({ mcpInfo, agentSecurity, onChangeSecurity }) => {
  const { t } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const [transport, setTransport] = useState<'http' | 'stdio'>('http');
  const [copied, setCopied] = useState(false);
  const [tokens, setTokens] = useState<AgentToken[]>([]);
  const [newName, setNewName] = useState('');
  const [newBudget, setNewBudget] = useState('2.0');
  const [newScopes, setNewScopes] = useState<AgentScope[]>(['read', 'discover']);
  const [createdToken, setCreatedToken] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);

  const loadTokens = useCallback(async () => {
    try {
      setTokens(await api.listAgentTokens());
    } catch {
      // Sidecar may not have agent routes yet
    }
  }, []);

  useEffect(() => {
    void loadTokens();
  }, [loadTokens]);

  const snippet = transport === 'http' ? mcpInfo?.http_config_snippet : mcpInfo?.config_snippet;

  const copySnippet = async () => {
    if (!snippet) return;
    try {
      await navigator.clipboard.writeText(JSON.stringify(snippet, null, 2));
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      notify(t('app.copyFailed'), 'error');
    }
  };

  const toggleScope = (scope: AgentScope) => {
    setNewScopes((prev) => (prev.includes(scope) ? prev.filter((s) => s !== scope) : [...prev, scope]));
  };

  const handleCreate = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!newName.trim() || newScopes.length === 0) return;
    setCreating(true);
    try {
      const created = await api.createAgentToken({
        name: newName.trim(),
        scopes: newScopes,
        daily_budget_usd: Math.max(0, Number(newBudget) || 0),
      });
      setCreatedToken(created.token);
      setNewName('');
      await loadTokens();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    } finally {
      setCreating(false);
    }
  };

  const handleRevoke = async (id: string) => {
    try {
      await api.revokeAgentToken(id);
      await loadTokens();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  return (
    <div className="space-y-6 py-2">
      <section className="space-y-3 border-b border-line pb-5">
        <p className="max-w-[60ch] text-[13px] leading-relaxed text-ink-2">{t('settings.mcpHint')}</p>
        {mcpInfo && (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="text-xs text-ink-3">
                {t('settings.mcpCounts', {
                  tools: (mcpInfo.tools || []).length,
                  resources: (mcpInfo.resources || []).length,
                  prompts: (mcpInfo.prompts || []).length,
                })}
              </div>
              <Segmented<'http' | 'stdio'>
                label="MCP transport"
                value={transport}
                onChange={setTransport}
                options={[
                  { id: 'http', label: 'Streamable HTTP' },
                  { id: 'stdio', label: 'stdio' },
                ]}
              />
            </div>
            <pre className="overflow-x-auto rounded-lg bg-rail p-4 font-mono text-xs leading-relaxed">
              {JSON.stringify(snippet, null, 2)}
            </pre>
            <div className="flex flex-wrap items-center gap-3">
              <Button
                icon={copied ? <Check className="size-3.5" /> : <Copy className="size-3.5" />}
                onClick={() => void copySnippet()}
                className="-ml-2.5"
              >
                {copied ? t('app.copied') : t('settings.copyJson')}
              </Button>
              {mcpInfo.cli_example && (
                <code className="text-[11px] text-ink-3">{mcpInfo.cli_example}</code>
              )}
            </div>
          </>
        )}
      </section>

      <section className="space-y-3 border-b border-line pb-5">
        <h3 className="flex items-center gap-1.5 text-[13px] font-medium">
          <Shield className="size-3.5 text-ink-2" />
          {t('settings.agentSecurity.title')}
        </h3>
        <label className="flex items-center justify-between gap-4 text-[13px]">
          <span className="text-ink-2">{t('settings.agentSecurity.requireMcpToken')}</span>
          <input
            type="checkbox"
            checked={Boolean(agentSecurity.require_token_for_mcp)}
            onChange={(e) => onChangeSecurity({ require_token_for_mcp: e.target.checked })}
          />
        </label>
        <label className="flex items-center justify-between gap-4 text-[13px]">
          <span className="text-ink-2">{t('settings.agentSecurity.requireA2aToken')}</span>
          <input
            type="checkbox"
            checked={Boolean(agentSecurity.require_token_for_a2a)}
            onChange={(e) => onChangeSecurity({ require_token_for_a2a: e.target.checked })}
          />
        </label>
      </section>

      <section className="space-y-3">
        <h3 className="flex items-center gap-1.5 text-[13px] font-medium">
          <KeyRound className="size-3.5 text-ink-2" />
          {t('settings.agentTokens.title')}
        </h3>
        <form onSubmit={(e) => void handleCreate(e)} className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <div className="min-w-44 flex-1">
              <input
                type="text"
                value={newName}
                onChange={(e) => setNewName(e.target.value)}
                placeholder={t('settings.agentTokens.namePlaceholder')}
                className={FIELD}
              />
            </div>
            <div className="w-[72px] shrink-0">
              <input
                type="number"
                min={0}
                step="0.5"
                aria-label={t('settings.agentTokens.dailyBudget')}
                value={newBudget}
                onChange={(e) => setNewBudget(e.target.value)}
                className={`${FIELD} text-right tabular-nums`}
                title={t('settings.agentTokens.dailyBudget')}
              />
            </div>
            <span className="shrink-0 text-xs text-ink-3">$/day</span>
            <Button
              type="submit"
              variant="primary"
              busy={creating}
              disabled={!newName.trim() || newScopes.length === 0}
              icon={<Plus className="size-3.5" />}
            >
              {t('settings.agentTokens.create')}
            </Button>
          </div>
          <div className="flex flex-wrap gap-3 text-xs text-ink-2">
            {ALL_SCOPES.map((sc) => (
              <label key={sc} className="flex items-center gap-1.5">
                <input
                  type="checkbox"
                  checked={newScopes.includes(sc)}
                  onChange={() => toggleScope(sc)}
                />
                <span className="font-mono">{sc}</span>
              </label>
            ))}
          </div>
        </form>

        {createdToken && (
          <div className="rounded-md border border-accent/40 bg-rail p-3 text-xs">
            <div className="font-medium text-ink">{t('settings.agentTokens.copyOnce')}</div>
            <div className="mt-1 flex items-center gap-2">
              <code className="min-w-0 flex-1 truncate font-mono text-accent">{createdToken}</code>
              <Button
                className="h-6"
                onClick={() => {
                  void navigator.clipboard.writeText(createdToken);
                  notify(t('app.copied'), 'success');
                }}
              >
                {t('app.copy')}
              </Button>
            </div>
          </div>
        )}

        {tokens.length > 0 && (
          <div className="divide-y divide-line">
            {tokens.map((tok) => (
              <div key={tok.id} className="flex items-center justify-between gap-3 py-2 text-xs">
                <div className="min-w-0">
                  <div className="font-medium">
                    {tok.name}{' '}
                    <span className="font-mono text-ink-3">({tok.token_prefix})</span>
                    {tok.revoked_at && <span className="ml-2 text-bad">{t('settings.agentTokens.revoked')}</span>}
                  </div>
                  <div className="text-ink-3">
                    {tok.scopes.join(', ')} · ${tok.daily_budget_usd.toFixed(2)}/day
                  </div>
                </div>
                {!tok.revoked_at && (
                  <Button
                    className="h-6 text-bad"
                    icon={<Trash2 className="size-3" />}
                    onClick={() => void handleRevoke(tok.id)}
                  >
                    {t('settings.agentTokens.revoke')}
                  </Button>
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};
