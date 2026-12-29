import type { UsageByProvider, UsageTotals } from '../types/folia';

/** Everything the provider processed, prompt cache included. */
export const totalTokens = (
  u: Pick<
    UsageTotals | UsageByProvider,
    'input_tokens' | 'output_tokens' | 'cache_creation_tokens' | 'cache_read_tokens'
  >
): number => u.input_tokens + u.output_tokens + (u.cache_creation_tokens || 0) + (u.cache_read_tokens || 0);

export const formatTokens = (n: number, locale: string): string =>
  new Intl.NumberFormat(locale, { notation: 'compact', maximumFractionDigits: 1 }).format(n).replace(/K$/, 'k');

/** A single call often costs less than a cent, so small amounts get four decimals unless `short`. */
export const formatCost = (n: number, locale: string, short = false): string => {
  const format = (value: number, digits: number) =>
    new Intl.NumberFormat(locale, {
      style: 'currency',
      currency: 'USD',
      currencyDisplay: 'narrowSymbol',
      minimumFractionDigits: 2,
      maximumFractionDigits: digits,
    }).format(value);
  if (short) return n > 0 && n < 0.005 ? `<${format(0.01, 2)}` : format(n, 2);
  return format(n, n > 0 && n < 1 ? 4 : 2);
};

/** List price per million tokens: `$2`, `$0.15`, `$0.075`. */
export const formatRate = (n: number, locale: string): string =>
  new Intl.NumberFormat(locale, {
    style: 'currency',
    currency: 'USD',
    currencyDisplay: 'narrowSymbol',
    minimumFractionDigits: Number.isInteger(n) ? 0 : 2,
    maximumFractionDigits: 4,
  }).format(n);

/** Amber from 80%, red once the limit is passed. */
export const budgetTone = (ratio: number): 'normal' | 'warn' | 'over' =>
  ratio > 1 ? 'over' : ratio >= 0.8 ? 'warn' : 'normal';

/** Sidecar timestamps without a zone are UTC. */
export function parseTimestamp(value?: string): number | null {
  if (!value) return null;
  const text = value.trim();
  if (/^\d+(\.\d+)?$/.test(text)) {
    const n = Number(text);
    // Epoch seconds or milliseconds; anything smaller is a duration.
    return n > 1e12 ? n : n > 1e9 ? n * 1000 : null;
  }
  if (!/^\d{4}-\d{2}-\d{2}/.test(text)) return null;
  const zoned = /(?:z|[+-]\d{2}:?\d{2})$/i.test(text) ? text : `${text.replace(' ', 'T')}Z`;
  const ms = Date.parse(zoned);
  return Number.isNaN(ms) ? null : ms;
}

const UNIT_MS: Record<string, number> = { ms: 1, s: 1000, m: 60_000, h: 3_600_000, d: 86_400_000 };

/** Anthropic sends a date, OpenAI a duration such as `1m30.5s` counted from the answer. */
export function parseReset(value: string | undefined, updatedAt: string | undefined): number | null {
  if (!value) return null;
  const date = parseTimestamp(value);
  if (date != null) return date;
  const start = parseTimestamp(updatedAt);
  if (start == null) return null;
  const text = value.trim();
  if (/^\d+(\.\d+)?$/.test(text)) return start + Number(text) * 1000;
  if (!/^(?:\d+(?:\.\d+)?(?:ms|[smhd]))+$/.test(text)) return null;
  let total = 0;
  for (const [, amount, unit] of text.matchAll(/(\d+(?:\.\d+)?)(ms|[smhd])/g)) total += Number(amount) * UNIT_MS[unit];
  return start + total;
}

/** `14:05` today, `Thu 14:05` within the week, `12 Mar` later. */
export function formatMoment(ms: number, locale: string): string {
  const date = new Date(ms);
  const time: Intl.DateTimeFormatOptions = { hour: '2-digit', minute: '2-digit' };
  if (date.toDateString() === new Date().toDateString()) return date.toLocaleTimeString(locale, time);
  if (ms - Date.now() < 6 * UNIT_MS.d) return date.toLocaleString(locale, { weekday: 'short', ...time });
  return date.toLocaleDateString(locale, { day: 'numeric', month: 'short' });
}

export function formatAgo(ms: number, locale: string): string {
  const rtf = new Intl.RelativeTimeFormat(locale, { numeric: 'auto', style: 'short' });
  const age = Math.max(0, Date.now() - ms);
  if (age < UNIT_MS.m) return rtf.format(0, 'second');
  if (age < UNIT_MS.h) return rtf.format(-Math.floor(age / UNIT_MS.m), 'minute');
  if (age < UNIT_MS.d) return rtf.format(-Math.floor(age / UNIT_MS.h), 'hour');
  return rtf.format(-Math.floor(age / UNIT_MS.d), 'day');
}
