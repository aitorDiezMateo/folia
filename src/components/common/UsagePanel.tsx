import React, { useCallback, useEffect, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { RefreshCw } from 'lucide-react';
import { api } from '../../services/api';
import { modelLabel, providerLabel } from '../../services/paper';
import { useFoliaStore } from '../../stores/useFoliaStore';
import { formatCost, formatTokens } from '../../services/usage';
import type { UsageSummary } from '../../types/folia';
import { Meter, ProviderUsage } from './ProviderUsage';
import { Button, ConfirmDelete, ErrorNotice, IconButton, Segmented, SkeletonLines } from './ui';

type WindowKey = '1h' | '5h' | '24h' | '7d' | '30d';

const WINDOWS: Record<WindowKey, { hours: number } | { days: number }> = {
  '1h': { hours: 1 },
  '5h': { hours: 5 },
  '24h': { hours: 24 },
  '7d': { days: 7 },
  '30d': { days: 30 },
};

/** `section_easy_read` reads as "Section easy read" when there is no translation for it. */
const humanize = (operation: string): string => {
  const text = operation.replace(/[_-]+/g, ' ').trim();
  return text.charAt(0).toUpperCase() + text.slice(1);
};

interface UsageTableProps {
  title: string;
  /** The first column is the row's name; the rest are figures. */
  columns: string[];
  rows: Array<{ key: string; name: string; hint?: string; cells: React.ReactNode[] }>;
}

const UsageTable: React.FC<UsageTableProps> = ({ title, columns, rows }) => (
  <section className="pt-6">
    <h3 className="text-[13px] font-medium">{title}</h3>
    <div role="region" aria-label={title} tabIndex={0} className="mt-1.5 overflow-x-auto">
    <table className="w-full min-w-[29rem] table-fixed text-xs tabular-nums">
      <thead>
        <tr className="border-b border-line text-ink-3">
          {columns.map((column, i) => (
            <th
              key={column}
              scope="col"
              className={`py-1.5 font-normal ${i === 0 ? 'w-[34%] text-left' : 'pl-2 text-right'}`}
            >
              {column}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => (
          <tr key={row.key} className="border-b border-line last:border-0">
            <th scope="row" data-tip={row.hint || row.name} className="truncate py-2 text-left font-normal">
              {row.name}
            </th>
            {row.cells.map((cell, i) => (
              <td key={i} className="py-2 pl-2 text-right text-ink-2">
                {cell}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
    </div>
  </section>
);

/** What recent AI work used, by provider, kind of work and model. `budget` is in dollars; 0 means no limit. */
export const UsagePanel: React.FC<{ budget: number }> = ({ budget }) => {
  const { t, i18n } = useTranslation();
  const notify = useFoliaStore((s) => s.notify);
  const [range, setRange] = useState<WindowKey>('30d');
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [busy, setBusy] = useState(true);
  const [failed, setFailed] = useState(false);
  // Only the latest request may write, so a slow answer cannot bring back figures that were just reset.
  const latest = useRef(0);

  const load = useCallback(async () => {
    const turn = ++latest.current;
    setBusy(true);
    setFailed(false);
    try {
      const res = await api.getUsage(WINDOWS[range]);
      if (turn === latest.current) setUsage(res);
    } catch {
      if (turn === latest.current) {
        // Figures from another window must not stay under the new one.
        setUsage(null);
        setFailed(true);
      }
    } finally {
      if (turn === latest.current) setBusy(false);
    }
  }, [range]);

  useEffect(() => {
    void load();
  }, [load]);

  const reset = async () => {
    try {
      await api.clearUsage();
      await load();
    } catch (err: any) {
      notify(err?.message || t('app.requestFailed'), 'error');
    }
  };

  const locale = i18n.language;
  const exact = new Intl.NumberFormat(locale);
  const percent = new Intl.NumberFormat(locale, { style: 'percent', maximumFractionDigits: 1 });
  const tokens = (n: number) => <span data-tip={exact.format(n)}>{formatTokens(n, locale)}</span>;
  const cost = (n: number) => formatCost(n, locale);

  const totals = usage?.totals;
  const providers = usage?.by_provider || [];
  const hasLimits = Object.keys(usage?.rate_limits || {}).length > 0;
  const monthCost = usage?.month_cost_usd;
  const recorded = Boolean(totals?.calls || monthCost || providers.some((p) => p.windows.d30.calls));
  const stats: Array<[string, React.ReactNode]> = totals
    ? [
        [
          t('settings.usageStats.tokens'),
          <>
            {tokens(totals.input_tokens)}
            <span className="text-ink-3"> / </span>
            {tokens(totals.output_tokens)}
          </>,
        ],
        [t('settings.usageStats.cacheHitRate'), percent.format(totals.cache_hit_rate)],
        [t('settings.usageStats.estimatedCost'), cost(totals.estimated_cost_usd)],
        [t('settings.usageStats.calls'), exact.format(totals.calls)],
      ]
    : [];

  return (
    <div className="py-3.5" aria-busy={busy}>
      <div className="flex min-h-7 flex-wrap items-center justify-between gap-3">
        <Segmented<WindowKey>
          label={t('settings.usageStats.window')}
          value={range}
          onChange={setRange}
          options={(Object.keys(WINDOWS) as WindowKey[]).map((id) => ({
            id,
            label: t(`settings.usageStats.windows.${id}`),
          }))}
        />
        <div className="flex items-center gap-1">
          <IconButton label={t('settings.usageStats.refresh')} disabled={busy} onClick={() => void load()}>
            <RefreshCw className={`size-3.5 ${busy ? 'animate-spin' : ''}`} />
          </IconButton>
          {recorded && (
            <ConfirmDelete
              label={t('settings.resetUsage')}
              confirmLabel={t('settings.confirmResetUsage')}
              onConfirm={() => void reset()}
            />
          )}
        </div>
      </div>

      {failed && (
        <ErrorNotice
          className="mt-3"
          title={t('settings.usageStats.failed')}
          action={
            <Button size="sm" variant="outline" onClick={() => void load()}>
              {t('app.retry')}
            </Button>
          }
        />
      )}

      {monthCost != null && budget > 0 && (
        <Meter
          className="pt-3"
          label={t('settings.usageStats.monthlyBudget')}
          ratio={monthCost / budget}
          value={t('settings.usageStats.ofBudget', {
            cost: formatCost(monthCost, locale, true),
            budget: formatCost(budget, locale, true),
            percent: percent.format(monthCost / budget),
          })}
        />
      )}

      {!usage || !totals ? (
        !failed && <SkeletonLines lines={4} className="py-4" />
      ) : (
        <>
          {totals.calls === 0 ? (
            <p className="max-w-[56ch] py-3 text-[13px] leading-relaxed text-ink-2">
              {recorded || range !== '30d' ? t('settings.usageStats.emptyWindow') : t('settings.usageStats.empty')}
            </p>
          ) : (
            <dl className="mt-3 grid grid-cols-2 gap-y-4 divide-line border-y border-line py-3 sm:grid-cols-[1.4fr_1fr_1fr_0.7fr] sm:divide-x">
              {stats.map(([label, value]) => (
                <div key={label} className="min-w-0 sm:px-3.5 sm:first:pl-0 sm:last:pr-0">
                  <dt className="text-xs text-ink-3">{label}</dt>
                  <dd className="mt-1 whitespace-nowrap text-[17px] font-semibold tabular-nums tracking-[-0.01em]">
                    {value}
                  </dd>
                </div>
              ))}
            </dl>
          )}

          {(providers.length > 0 || hasLimits) && (
            <ProviderUsage providers={providers} rateLimits={usage.rate_limits || {}} />
          )}

          {totals.calls > 0 && (
            <>
              <UsageTable
                title={t('settings.usageStats.byOperation')}
                columns={[
                  t('settings.usageStats.operation'),
                  t('settings.usageStats.calls'),
                  t('settings.usageStats.in'),
                  t('settings.usageStats.out'),
                  t('settings.usageStats.cached'),
                  t('settings.usageStats.cost'),
                ]}
                rows={usage.by_operation.map((row) => ({
                  key: row.operation,
                  name: t(`settings.operations.${row.operation}`, { defaultValue: humanize(row.operation) }),
                  cells: [
                    exact.format(row.calls),
                    tokens(row.input_tokens),
                    tokens(row.output_tokens),
                    tokens(row.cache_read_tokens),
                    cost(row.estimated_cost_usd),
                  ],
                }))}
              />
              <UsageTable
                title={t('settings.usageStats.byModel')}
                columns={[
                  t('settings.model'),
                  t('settings.usageStats.calls'),
                  t('settings.usageStats.in'),
                  t('settings.usageStats.out'),
                  t('settings.usageStats.cost'),
                ]}
                rows={usage.by_model.map((row) => {
                  const provider = providerLabel(row.provider);
                  return {
                    key: `${row.provider}|${row.model}`,
                    name: row.model ? `${provider} / ${modelLabel(row.provider, row.model)}` : provider,
                    hint: `${row.provider}/${row.model}`,
                    cells: [
                      exact.format(row.calls),
                      tokens(row.input_tokens),
                      tokens(row.output_tokens),
                      cost(row.estimated_cost_usd),
                    ],
                  };
                })}
              />
              {(usage.by_actor || []).some((a) => a.actor_type === 'agent') && (
                <UsageTable
                  title={t('settings.usageStats.byActor')}
                  columns={[
                    t('settings.usageStats.actor'),
                    t('settings.usageStats.calls'),
                    t('settings.usageStats.in'),
                    t('settings.usageStats.out'),
                    t('settings.usageStats.cost'),
                  ]}
                  rows={(usage.by_actor || []).map((row) => ({
                    key: row.actor_type,
                    name: t(`settings.usageStats.actors.${row.actor_type}`, { defaultValue: humanize(row.actor_type) }),
                    cells: [
                      exact.format(row.calls),
                      tokens(row.input_tokens),
                      tokens(row.output_tokens),
                      cost(row.estimated_cost_usd),
                    ],
                  }))}
                />
              )}
              <p className="pt-4 text-xs leading-relaxed text-ink-3">{t('settings.usageStats.costNote')}</p>
            </>
          )}
        </>
      )}
    </div>
  );
};
