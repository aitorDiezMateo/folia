import React, { useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { X } from 'lucide-react';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { TableChartData } from '../../types/folia';
import { IconButton } from '../common/ui';
import { FlowCanvas, type FlowEdge, type FlowNode } from './FlowCanvas';
import { ResultChart } from './ResultChart';

export type MarkdownVisualKind = 'flow' | 'chart' | 'anim';

interface MarkdownVisualBlockProps {
  kind: MarkdownVisualKind;
  /** Raw content of the fence. */
  source: string;
  compact: boolean;
  /** Rendered instead when the content is not a usable visual. */
  fallback?: React.ReactNode;
}

/* ---------- Parsing: everything here was written by a model ---------- */

const text = (v: unknown): string => (v === null || v === undefined || typeof v === 'object' ? '' : String(v).trim());
const isRecord = (v: unknown): v is Record<string, any> => typeof v === 'object' && v !== null && !Array.isArray(v);
const records = (v: unknown): Array<Record<string, any>> => (Array.isArray(v) ? v.filter(isRecord) : []);

function parseObject(source: string): Record<string, any> | null {
  try {
    const value: unknown = JSON.parse(source);
    return isRecord(value) ? value : null;
  } catch {
    return null;
  }
}

interface FlowSpec {
  title: string;
  nodes: FlowNode[];
  edges: FlowEdge[];
  explanations: Record<string, string>;
}

function parseFlow(source: string): FlowSpec | null {
  const raw = parseObject(source);
  if (!raw) return null;
  const nodes = new Map<string, FlowNode>();
  const explanations: Record<string, string> = {};
  for (const n of records(raw.nodes)) {
    const id = text(n.id) || text(n.label);
    if (!id || nodes.has(id)) continue;
    nodes.set(id, {
      id,
      label: text(n.label) || id,
      sublabel: text(n.sublabel) || undefined,
      mono: text(n.mono) || text(n.tensor_shape) || undefined,
      clickable: true,
    });
    explanations[id] = text(n.explanation);
  }
  if (!nodes.size) return null;

  const used = new Set<string>();
  const edges = records(raw.edges).map<FlowEdge>((e, i) => {
    let id = text(e.id);
    if (!id || used.has(id)) id = `edge-${i}`;
    used.add(id);
    return { id, source: text(e.source), target: text(e.target), label: text(e.label) || undefined };
  });
  return { title: text(raw.title), nodes: [...nodes.values()], edges, explanations };
}

/** Models quote numbers now and then: "28.4", "1,024" and "93%" should still plot. */
function toNumber(v: unknown): unknown {
  if (typeof v !== 'string') return v;
  const clean = v.trim().replace(/\s*%$/, '');
  const plain = /^[-+]?\d{1,3}(,\d{3})+(\.\d+)?$/.test(clean) ? clean.replace(/,/g, '') : clean;
  return plain !== '' && Number.isFinite(Number(plain)) ? Number(plain) : v;
}

function parseChart(source: string): TableChartData | null {
  const raw = parseObject(source);
  const xKey = text(raw?.x_key);
  if (!raw || !xKey) return null;
  const seen = new Set<string>();
  const candidates = records(raw.series).filter((s) => {
    const key = text(s.key);
    if (!key || seen.has(key)) return false;
    seen.add(key);
    return true;
  });
  const data = records(raw.data).map((row) => {
    const next = { ...row };
    seen.forEach((key) => {
      next[key] = toNumber(row[key]);
    });
    return next;
  });
  const series = candidates
    .map((s) => ({ key: text(s.key), label: text(s.label) || text(s.key), color: text(s.color) }))
    .filter((s) => data.some((row) => typeof row[s.key] === 'number'));
  if (!series.length) return null;
  return {
    title: text(raw.title),
    chart_type: raw.chart_type === 'line' ? 'line' : 'bar',
    x_key: xKey,
    series,
    data,
    insight: text(raw.insight),
  };
}

/** Markup, and not a fragment cut off halfway through a tag. */
const parseAnimation = (source: string): string | null => {
  const html = source.trim();
  return /<(?:!doctype|[a-z])[^>]*>/i.test(html) && html.endsWith('>') ? html : null;
};

/* ---------- Animation document ---------- */

const PALETTE = [
  '--bg-canvas', '--bg-rail', '--bg-elevated', '--bg-hover', '--ink', '--ink-2', '--ink-3', '--line', '--line-strong',
  '--accent', '--accent-soft', '--ok', '--warn', '--bad',
  '--series-1', '--series-2', '--series-3', '--series-4', '--series-5', '--series-6',
];

/** Inline code only: a generated animation has no reason to reach the network. */
const CSP =
  "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data: blob:; media-src data: blob:; font-src data:";

function animationDocument(html: string, isDark: boolean): string {
  const theme = getComputedStyle(document.documentElement);
  const vars = PALETTE.map((name) => `${name}:${theme.getPropertyValue(name).trim()}`).join(';');
  const head = `<meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${CSP}">
<style>
:root{color-scheme:${isDark ? 'dark' : 'light'};${vars}}
html,body{margin:0;background:var(--bg-canvas);color:var(--ink);font:14px/1.5 Inter,ui-sans-serif,system-ui,"Segoe UI",sans-serif}
@media (prefers-reduced-motion:reduce){*,::before,::after{animation-duration:1ms!important;animation-iteration-count:1!important}}
</style>`;

  // A complete document keeps its own layout; ours only sets defaults ahead of its styles.
  if (/<head[\s>]/i.test(html)) return html.replace(/<head(?:\s[^>]*)?>/i, (tag) => `${tag}${head}`);
  if (/<html[\s>]/i.test(html)) return html.replace(/<html(?:\s[^>]*)?>/i, (tag) => `${tag}<head>${head}</head>`);
  if (/<body[\s>]/i.test(html)) return `<!doctype html><html><head>${head}</head>${html.replace(/^\s*<!doctype[^>]*>/i, '')}</html>`;
  return `<!doctype html><html><head>${head}
<style>
body{box-sizing:border-box;min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;padding:12px}
body>svg{display:block;width:100%;height:auto;max-height:calc(100vh - 24px)}
</style></head><body>${html}</body></html>`;
}

/* ---------- Blocks ---------- */

/* `div` and `span` rather than `p`, `h3` and `code`: these sit inside .editorial-prose, which styles those tags. */

const VisualTitle: React.FC<{ children: string }> = ({ children }) =>
  children ? <div className="mb-2 text-[13px] font-semibold leading-snug text-ink">{children}</div> : null;

const FlowBlock = React.memo<{ spec: FlowSpec; compact: boolean }>(({ spec, compact }) => {
  const { t } = useTranslation();
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const nodes = useMemo(() => spec.nodes.map((n) => ({ ...n, title: t('studio.clickToInspect') })), [spec, t]);
  const selected = spec.nodes.find((n) => n.id === selectedId);
  const activeNodeIds = useMemo(() => (selectedId ? [selectedId] : undefined), [selectedId]);
  const activeEdgeIds = useMemo(
    () => (selectedId ? spec.edges.filter((e) => e.source === selectedId || e.target === selectedId).map((e) => e.id) : undefined),
    [spec, selectedId]
  );

  return (
    <>
      <VisualTitle>{spec.title}</VisualTitle>
      <div className={compact ? 'h-[240px]' : 'h-[320px]'}>
        <FlowCanvas
          embedded
          label={spec.title || t('visual.names.flow')}
          nodes={nodes}
          edges={spec.edges}
          activeNodeIds={activeNodeIds}
          activeEdgeIds={activeEdgeIds}
          onNodeClick={(id) => setSelectedId((prev) => (prev === id ? null : id))}
          onPaneClick={() => setSelectedId(null)}
        />
      </div>
      {selected && (
        <div className="flex items-start justify-between gap-3 border-t border-line pt-2.5" aria-live="polite">
          <div className="min-w-0 flex-1 text-[13px] leading-[1.55]">
            <div className="flex flex-wrap items-baseline gap-x-2.5 gap-y-1">
              <span className="font-semibold text-ink">{selected.label}</span>
              {selected.sublabel && <span className="text-xs text-ink-2">{selected.sublabel}</span>}
              {selected.mono && <span className="font-mono text-[11.5px] text-accent">{selected.mono}</span>}
            </div>
            {spec.explanations[selected.id] && (
              <div className="mt-1 max-w-[72ch] text-ink-2">{spec.explanations[selected.id]}</div>
            )}
          </div>
          <IconButton label={t('visual.closeDetails')} onClick={() => setSelectedId(null)}>
            <X className="size-3.5" />
          </IconButton>
        </div>
      )}
    </>
  );
});
FlowBlock.displayName = 'FlowBlock';

const ChartBlock = React.memo<{ chart: TableChartData }>(({ chart }) => (
  <>
    <VisualTitle>{chart.title}</VisualTitle>
    {chart.insight && <div className="mb-4 max-w-[72ch] text-[13px] leading-[1.55] text-ink-2">{chart.insight}</div>}
    <div className="overflow-x-auto">
      <div className="@container min-w-[360px]">
        <ResultChart chart={chart} />
      </div>
    </div>
  </>
));
ChartBlock.displayName = 'ChartBlock';

const AnimationBlock = React.memo<{ html: string; compact: boolean }>(({ html, compact }) => {
  const { t } = useTranslation();
  const isDark = useFoliaStore((s) => s.isDark);
  const srcDoc = useMemo(() => animationDocument(html, isDark), [html, isDark]);
  return (
    <iframe
      title={t('visual.names.anim')}
      sandbox="allow-scripts"
      srcDoc={srcDoc}
      style={{ colorScheme: isDark ? 'dark' : 'light' }}
      className={`block w-full rounded-lg border border-line ${compact ? 'h-[260px]' : 'h-[360px]'}`}
    />
  );
});
AnimationBlock.displayName = 'AnimationBlock';

/** A `folia-flow`, `folia-chart` or `folia-anim` fence, drawn live. */
export const MarkdownVisualBlock: React.FC<MarkdownVisualBlockProps> = ({ kind, source, compact, fallback = null }) => {
  const flow = useMemo(() => (kind === 'flow' ? parseFlow(source) : null), [kind, source]);
  const chart = useMemo(() => (kind === 'chart' ? parseChart(source) : null), [kind, source]);
  const html = useMemo(() => (kind === 'anim' ? parseAnimation(source) : null), [kind, source]);

  if (!flow && !chart && !html) return <>{fallback}</>;
  return (
    <div className="folia-visual my-5 min-w-0 font-sans">
      {flow && <FlowBlock spec={flow} compact={compact} />}
      {chart && <ChartBlock chart={chart} />}
      {html && <AnimationBlock html={html} compact={compact} />}
    </div>
  );
};
