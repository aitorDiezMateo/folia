import React from 'react';
import { useTranslation } from 'react-i18next';
import { modelLabel, providerLabel } from '../../services/paper';
import {
  budgetTone,
  formatAgo,
  formatCost,
  formatMoment,
  formatTokens,
  parseReset,
  parseTimestamp,
  totalTokens,
} from '../../services/usage';
import type { ProviderRateLimits, UsageByProvider } from '../../types/folia';

const BAR = { normal: 'bg-ink-2', warn: 'bg-warn', over: 'bg-bad' };
const TEXT = { normal: 'text-ink-2', warn: 'text-warn', over: 'text-bad' };

/** A labelled hairline that fills as the allowance is used. */
export const Meter: React.FC<{ label: string; value: string; ratio: number; className?: string }> = ({
  label,
  value,
  ratio,
  className = '',
}) => {
  const tone = budgetTone(ratio);
  const filled = Math.min(1, Math.max(0, ratio)) * 100;
  return (
    <div className={className}>
      <div className="flex items-baseline justify-between gap-4 text-xs">
        <span className="shrink-0 text-ink-2">{label}</span>
        <span className={`min-w-0 truncate tabular-nums ${TEXT[tone]}`} data-tip={value}>
          {value}
        </span>
      </div>
      <div
        role="meter"
        aria-label={label}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(filled)}
        aria-valuetext={value}
        className="mt-1.5 h-0.5 overflow-hidden bg-line"
      >
        <div className={`h-full ${BAR[tone]}`} style={{ width: `${filled}%` }} />
      </div>
    </div>
  );
};

const RateLimits: React.FC<{ limits: ProviderRateLimits }> = ({ limits }) => {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const percent = new Intl.NumberFormat(locale, { style: 'percent', maximumFractionDigits: 1 });

  const withReset = (text: string, reset?: string): string => {
    const at = parseReset(reset, limits.updated_at);
    // A reset that has passed says nothing about the present; "Updated …" already dates the figures.
    if (at == null || at <= Date.now()) return text;
    return `${text} · ${t('settings.usageStats.resetsAt', { time: formatMoment(at, locale) })}`;
  };

  const meters: Array<{ key: string; label: string; ratio: number; value: string }> = [];
  const add = (key: 'requests' | 'input_tokens' | 'output_tokens' | 'tokens', label: string): boolean => {
    const limit = limits[`${key}_limit`];
    const remaining = limits[`${key}_remaining`];
    // Headers are passed through, so a malformed one may arrive as text.
    if (typeof limit !== 'number' || typeof remaining !== 'number' || limit <= 0) return false;
    const text = t('settings.usageStats.remainingOf', {
      remaining: formatTokens(remaining, locale),
      limit: formatTokens(limit, locale),
    });
    meters.push({ key, label, ratio: 1 - remaining / limit, value: withReset(text, limits[`${key}_reset`]) });
    return true;
  };
  add('requests', t('settings.usageStats.requestsMin'));
  const input = add('input_tokens', t('settings.usageStats.inputTokensMin'));
  const output = add('output_tokens', t('settings.usageStats.outputTokensMin'));
  if (!input && !output) add('tokens', t('settings.usageStats.tokensMin'));

  for (const w of limits.windows || []) {
    if (w.utilization == null) continue;
    meters.push({
      key: `window-${w.name}`,
      label: t('settings.usageStats.planWindow', { name: w.name.replace(/_/g, ' ') }),
      ratio: w.utilization,
      value: withReset(t('settings.usageStats.used', { percent: percent.format(w.utilization) }), w.reset),
    });
  }
  if (!meters.length) return null;

  const updated = parseTimestamp(limits.updated_at);
  const source = [
    limits.model && modelLabel(undefined, limits.model),
    updated != null && t('settings.usageStats.updatedAgo', { time: formatAgo(updated, locale) }),
  ].filter(Boolean);

  return (
    <div className="pt-3">
      <div className="flex items-baseline justify-between gap-4 text-xs text-ink-3">
        <span className="shrink-0">{t('settings.usageStats.liveLimits')}</span>
        <span className="min-w-0 truncate">{source.join(' · ')}</span>
      </div>
      <div className="mt-2 space-y-2.5">
        {meters.map(({ key, ...meter }) => (
          <Meter key={key} {...meter} />
        ))}
      </div>
    </div>
  );
};

const ROLLING = [
  ['h1', '1h'],
  ['h5', '5h'],
  ['d7', '7d'],
  ['d30', '30d'],
] as const;

const CLOUD = new Set(['anthropic', 'openai', 'gemini']);

const hasFigures = (limits?: ProviderRateLimits | null): limits is ProviderRateLimits =>
  Boolean(
    limits &&
      (limits.requests_limit ||
        limits.input_tokens_limit ||
        limits.output_tokens_limit ||
        limits.tokens_limit ||
        limits.windows?.some((w) => w.utilization != null))
  );

/** Each provider's usage in the chosen window, its rolling totals and the limits it last reported. */
export const ProviderUsage: React.FC<{
  providers: UsageByProvider[];
  rateLimits: Record<string, ProviderRateLimits>;
}> = ({ providers, rateLimits }) => {
  const { t, i18n } = useTranslation();
  const locale = i18n.language;
  const byKey = new Map(providers.map((p) => [p.provider, p]));
  // A provider can report limits without having any usage in this window.
  const keys = [...byKey.keys(), ...Object.keys(rateLimits).filter((key) => !byKey.has(key))];

  return (
    <section className="pt-6">
      <h3 className="text-[13px] font-medium">{t('settings.usageStats.byProvider')}</h3>
      <div className="mt-1.5 border-t border-line">
        {keys.map((key) => {
          const usage = byKey.get(key);
          const limits = usage?.rate_limits || rateLimits[key];
          return (
            <div key={key} className="border-b border-line py-3">
              <div className="flex items-baseline justify-between gap-4 text-[13px]">
                <h4 className="font-medium">{providerLabel(key)}</h4>
                {usage && (
                  <span className="tabular-nums">
                    {t('settings.usageStats.providerTotal', {
                      tokens: formatTokens(totalTokens(usage), locale),
                      cost: formatCost(usage.estimated_cost_usd, locale),
                    })}
                  </span>
                )}
              </div>
              {usage?.windows && (
                <dl className="mt-1.5 flex flex-wrap justify-between gap-x-3 gap-y-1 text-xs tabular-nums">
                  {ROLLING.map(([bucket, name]) => {
                    const w = usage.windows[bucket];
                    return (
                      <div key={bucket} className="flex gap-1.5 whitespace-nowrap">
                        <dt className="text-ink-3">{t(`settings.usageStats.windows.${name}`)}</dt>
                        <dd className="text-ink-2">
                          {formatTokens(w?.tokens || 0, locale)}{' '}
                          <span className="text-ink-3">({formatCost(w?.estimated_cost_usd || 0, locale, true)})</span>
                        </dd>
                      </div>
                    );
                  })}
                </dl>
              )}
              {hasFigures(limits) ? (
                <RateLimits limits={limits} />
              ) : (
                CLOUD.has(key) && <p className="pt-2 text-xs text-ink-3">{t('settings.usageStats.noLimitsYet')}</p>
              )}
            </div>
          );
        })}
      </div>
      <p className="pt-3 text-xs leading-relaxed text-ink-3">{t('settings.usageStats.subscriptionLimitsNote')}</p>
    </section>
  );
};
