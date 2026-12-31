import React, { useCallback, useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Check, Copy, Plus, Trash2 } from 'lucide-react';
import { api } from '../../services/api';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { AgentScope, AgentToken, McpInfo } from '../../types/folia';
import { AgentApps } from './AgentApps';
import { FIELD } from './field';
import { formatCost } from '../../services/usage';
import { Button, ConfirmDelete, Field, Switch } from './ui';

const ALL_SCOPES: AgentScope[] = ['read', 'discover', 'write', 'spend_llm'];

interface Props {
  mcpInfo: McpInfo | null;
  agentSecurity: Record<string, any>;
  onChangeSecurity: (patch: Record<string, any>) => void;
}

/** One permission: what it allows, what follows from it, and its switch. */
const Option: React.FC<{
  label: string;
  hint?: string;
  checked: boolean;
  onChange: (on: boolean) => void;
  children?: React.ReactNode;
}> = ({ label, hint, checked, onChange, children }) => (
  <div className="flex items-start justify-between gap-6 py-3">
    <div className="min-w-0">
      <div className="text-[13px]">{label}</div>
      {hint && <p className="mt-0.5 max-w-[60ch] text-xs leading-relaxed text-ink-2">{hint}</p>}
      {children}
    </div>
    <span className="mt-0.5 flex">
      <Switch label={label} checked={checked} onChange={onChange} />
    </span>
  </div>
);

export const McpAgentsSettings: React.FC<Props> = ({ mcpInfo, agentSecurity, onChangeSecurity }) => {
  const { t, i18n } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const [tokens, setTokens] = useState<AgentToken[]>([]);
  const [newName, setNewName] = useState('');
  const [newBudget, setNewBudget] = useState('2.0');
  const [newScopes, setNewScopes] = useState<AgentScope[]>(['read', 'discover']);
  const [createdToken, setCreatedToken] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [dailyLimit, setDailyLimit] = useState(String(agentSecurity.daily_agent_budget_usd ?? 5));
  const localScopes: AgentScope[] = agentSecurity.local_agent_scopes ?? ['read', 'discover', 'write'];
  const maySpend = localScopes.includes('spend_llm');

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

  const [tokenCopied, setTokenCopied] = useState(false);

  const copy = async (text: string, mark: (done: boolean) => void) => {
    try {
      await navigator.clipboard.writeText(text);
      mark(true);
      setTimeout(() => mark(false), 1800);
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
      <AgentApps info={mcpInfo} />

      <section className="border-t border-line pt-5">
        <h3 className="text-[13px] font-medium">{t('settings.agentSecurity.title')}</h3>
        <p className="mt-0.5 max-w-[64ch] text-xs leading-relaxed text-ink-2">{t('settings.agentSecurity.hint')}</p>
        <div className="mt-1 divide-y divide-line">
          <Option
            label={t('settings.agentSecurity.spend')}
            hint={t(maySpend ? 'settings.agentSecurity.spendOn' : 'settings.agentSecurity.spendOff')}
            checked={maySpend}
            onChange={(on) =>
              onChangeSecurity({
                local_agent_scopes: on ? [...localScopes, 'spend_llm'] : localScopes.filter((sc) => sc !== 'spend_llm'),
              })
            }
          >
            {maySpend && (
              <label className="mt-2 flex items-center gap-2.5 text-xs text-ink-2">
                {t('settings.agentSecurity.dailyLimit')}
                <span className="w-20">
                  <input
                    type="number"
                    min={0}
                    step="0.5"
                    inputMode="decimal"
                    value={dailyLimit}
                    onChange={(e) => {
                      setDailyLimit(e.target.value);
                      const limit = Number(e.target.value);
                      if (limit > 0) onChangeSecurity({ daily_agent_budget_usd: limit });
                    }}
                    className={`${FIELD} text-right tabular-nums`}
                  />
                </span>
              </label>
            )}
          </Option>
          <Option
            label={t('settings.agentSecurity.shareReading')}
            hint={t('settings.agentSecurity.shareReadingHint')}
            checked={agentSecurity.share_reading_context ?? true}
            onChange={(on) => onChangeSecurity({ share_reading_context: on })}
          />
          <Option
            label={t('settings.agentSecurity.requireMcpToken')}
            hint={t('settings.agentSecurity.requireTokenHint')}
            checked={agentSecurity.require_token_for_mcp ?? true}
            onChange={(on) => onChangeSecurity({ require_token_for_mcp: on })}
          />
          <Option
            label={t('settings.agentSecurity.requireA2aToken')}
            checked={agentSecurity.require_token_for_a2a ?? true}
            onChange={(on) => onChangeSecurity({ require_token_for_a2a: on })}
          />
        </div>
      </section>

      <section className="space-y-3 border-t border-line pt-5">
        <div>
          <h3 className="text-[13px] font-medium">{t('settings.agentTokens.title')}</h3>
          <p className="mt-0.5 max-w-[64ch] text-xs leading-relaxed text-ink-2">{t('settings.agentTokens.hint')}</p>
        </div>
        <form onSubmit={(e) => void handleCreate(e)} className="space-y-3.5">
          <div className="flex flex-wrap gap-2.5">
            <Field label={t('settings.agentTokens.name')} className="min-w-44 flex-1">
              {(props) => (
                <input
                  {...props}
                  type="text"
                  value={newName}
                  onChange={(e) => setNewName(e.target.value)}
                  placeholder={t('settings.agentTokens.namePlaceholder')}
                  className={FIELD}
                />
              )}
            </Field>
            <Field label={t('settings.agentTokens.dailyBudget')} className="w-40">
              {(props) => (
                <input
                  {...props}
                  type="number"
                  min={0}
                  step="0.5"
                  value={newBudget}
                  onChange={(e) => setNewBudget(e.target.value)}
                  className={`${FIELD} text-right tabular-nums`}
                />
              )}
            </Field>
          </div>
          <fieldset>
            <legend className="mb-1.5 text-xs font-medium text-ink-2">{t('settings.agentTokens.scopes')}</legend>
            <div className="grid gap-x-4 gap-y-2 sm:grid-cols-2">
              {ALL_SCOPES.map((sc) => (
                <label key={sc} className="flex min-h-6 items-center gap-2 text-[13px]">
                  <input type="checkbox" checked={newScopes.includes(sc)} onChange={() => toggleScope(sc)} />
                  {t(`settings.agentTokens.scopeNames.${sc}`)}
                </label>
              ))}
            </div>
          </fieldset>
          <Button
            type="submit"
            variant="outline"
            busy={creating}
            disabled={!newName.trim() || newScopes.length === 0}
            icon={<Plus className="size-3.5" />}
          >
            {t('settings.agentTokens.create')}
          </Button>
        </form>

        {createdToken && (
          <div role="status" className="fade-up rounded-lg bg-accent-soft p-3 text-xs">
            <div className="font-medium text-ink">{t('settings.agentTokens.copyOnce')}</div>
            <div className="mt-1 flex items-center gap-2">
              <code className="min-w-0 flex-1 select-all break-all font-mono text-ink">{createdToken}</code>
              <Button
                size="sm"
                variant="outline"
                icon={tokenCopied ? <Check className="size-3.5 text-ok" /> : <Copy className="size-3.5" />}
                onClick={() => void copy(createdToken, setTokenCopied)}
              >
                {tokenCopied ? t('app.copied') : t('app.copy')}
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
                  <div className="mt-0.5 leading-relaxed text-ink-2">
                    {tok.scopes.map((sc) => t(`settings.agentTokens.scopeNames.${sc}`, { defaultValue: sc })).join(', ')}
                    <span className="block text-ink-3">
                      {t('settings.agentTokens.perDay', { cost: formatCost(tok.daily_budget_usd, i18n.language, true) })}
                    </span>
                  </div>
                </div>
                {!tok.revoked_at && (
                  <ConfirmDelete
                    label={t('settings.agentTokens.revokeNamed', { name: tok.name })}
                    confirmLabel={t('settings.agentTokens.confirmRevoke')}
                    icon={<Trash2 className="size-3.5" />}
                    onConfirm={() => void handleRevoke(tok.id)}
                  />
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
};
