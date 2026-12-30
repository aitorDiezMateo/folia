import React, { Suspense, createContext, lazy, useContext, useMemo } from 'react';
import { useTranslation } from 'react-i18next';
import ReactMarkdown, { type Components, type ExtraProps } from 'react-markdown';
import remarkGfm from 'remark-gfm';
import remarkMath from 'remark-math';
import rehypeKatex from 'rehype-katex';
import type { MarkdownVisualKind } from '../copilot/MarkdownVisualBlock';
import { ErrorBoundary } from './ErrorBoundary';
import { PageChip } from './ui';

// React Flow, ELK and Recharts only load when an answer actually contains a visual.
const MarkdownVisualBlock = lazy(() =>
  import('../copilot/MarkdownVisualBlock').then((m) => ({ default: m.MarkdownVisualBlock }))
);

interface MarkdownRendererProps {
  content: string;
  className?: string;
  /** The content is still arriving, so an unfinished visual shows a placeholder instead of partial code. */
  streaming?: boolean;
  onCitationClick?: (page: number) => void;
  onRefNumberClick?: (refNum: number) => void;
}

/** Models emit both `$…$` and `\(…\)`; remark-math only understands the first. Code keeps its backslashes. */
function normalizeMath(text: string): string {
  return text
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`)/g)
    .map((part, i) =>
      i % 2
        ? part
        : part
            .replace(/\\\[([\s\S]+?)\\\]/g, (_m, body) => `\n$$\n${body.trim()}\n$$\n`)
            .replace(/\\\(([\s\S]+?)\\\)/g, (_m, body) => `$${body.trim()}$`)
    )
    .join('');
}

/** Rewrite prose only; code spans, fences and formulas pass through untouched. */
function outsideCodeAndMath(text: string, rewrite: (prose: string) => string): string {
  return text
    .split(/(```[\s\S]*?(?:```|$)|`[^`\n]*`|\$\$[\s\S]*?\$\$|\$[^$\n]+\$)/g)
    .map((part, i) => (i % 2 ? part : rewrite(part)))
    .join('');
}

/* ---------- Element renderers ----------
   Module-level on purpose: a component defined during render is a new type every time, and each streamed
   token would remount every diagram, chart and animation above it. What varies travels through context. */

interface RenderContext extends Pick<MarkdownRendererProps, 'onCitationClick' | 'onRefNumberClick'> {
  source: string;
  streaming: boolean;
  compact: boolean;
}

const MarkdownContext = createContext<RenderContext>({ source: '', streaming: false, compact: false });

const VISUAL_FENCE = /^language-folia-(flow|chart|anim)$/;

const visualHeight = (kind: MarkdownVisualKind, compact: boolean) =>
  kind === 'anim' ? (compact ? 'h-[260px]' : 'h-[360px]') : compact ? 'h-[240px]' : 'h-[320px]';

const VisualPlaceholder: React.FC<{ kind: MarkdownVisualKind; compact: boolean }> = ({ kind, compact }) => {
  const { t } = useTranslation();
  return (
    <div className="folia-visual my-5 font-sans" role="status">
      <div className="mb-2 text-[13px] text-ink-3">{t(`visual.streaming.${kind}`)}</div>
      <div className={`skeleton ${visualHeight(kind, compact)}`} aria-hidden />
    </div>
  );
};

const VisualSource: React.FC<{ source: string }> = ({ source }) => {
  const { t } = useTranslation();
  return (
    <details className="folia-visual my-4">
      <summary className="cursor-pointer font-sans text-[13px] text-ink-3 hover:text-ink">{t('visual.invalid')}</summary>
      <pre>
        <code>{source}</code>
      </pre>
    </details>
  );
};

/** Visual fences replace the whole `<pre>`; react-markdown would otherwise wrap the drawing in a code box. */
const Pre: React.FC<React.ComponentProps<'pre'> & ExtraProps> = ({ node, children, ...rest }) => {
  const { source, streaming, compact } = useContext(MarkdownContext);
  const code = node?.children[0];
  const classes = code?.type === 'element' ? code.properties.className : undefined;
  const kind = (Array.isArray(classes) ? classes : [])
    .map((name) => VISUAL_FENCE.exec(String(name).toLowerCase())?.[1])
    .find(Boolean) as MarkdownVisualKind | undefined;
  if (!kind || code?.type !== 'element') {
    // Long lines scroll sideways, so the keyboard has to be able to reach the block.
    return (
      <pre tabIndex={0} {...rest}>
        {children}
      </pre>
    );
  }

  const first = code.children[0];
  const raw = first?.type === 'text' ? first.value : '';
  // An unclosed fence runs to the end of the text, so only a closed one ends with its own marker.
  const written = source.slice(node?.position?.start.offset ?? 0, node?.position?.end.offset);
  const closed = /\n[ \t>]*(?:`{3,}|~{3,})\s*$/.test(written);
  if (streaming && !closed) return <VisualPlaceholder kind={kind} compact={compact} />;

  const fallback = <VisualSource source={raw} />;
  return (
    <ErrorBoundary fallback={fallback} resetKey={raw}>
      <Suspense fallback={<VisualPlaceholder kind={kind} compact={compact} />}>
        <MarkdownVisualBlock kind={kind} source={raw} compact={compact} fallback={fallback} />
      </Suspense>
    </ErrorBoundary>
  );
};

const Table: React.FC<React.ComponentProps<'table'>> = ({ children }) => (
  <div tabIndex={0} className="table-scroll my-3 w-full max-w-full overflow-x-auto">
    <table>{children}</table>
  </div>
);

const Anchor: React.FC<React.ComponentProps<'a'>> = ({ href, children, title }) => {
  const { onCitationClick, onRefNumberClick } = useContext(MarkdownContext);
  if (href?.startsWith('#folia-page-')) {
    const page = Number(href.slice('#folia-page-'.length));
    return <PageChip onClick={() => onCitationClick?.(page)}>{children}</PageChip>;
  }
  if (href?.startsWith('#folia-ref-')) {
    const refNum = Number(href.slice('#folia-ref-'.length));
    return (
      <button type="button" onClick={() => onRefNumberClick?.(refNum)} className="text-accent hover:underline">
        {children}
      </button>
    );
  }
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="text-accent underline decoration-accent/40 underline-offset-3 hover:decoration-accent"
      title={title}
    >
      {children}
    </a>
  );
};

const COMPONENTS: Components = { pre: Pre, table: Table, a: Anchor };

export const MarkdownRenderer: React.FC<MarkdownRendererProps> = React.memo(
  ({ content, className = '', streaming = false, onCitationClick, onRefNumberClick }) => {
    const compact = className.includes('chat-prose');
    const linkRefs = Boolean(onRefNumberClick);
    const processed = useMemo(
      () =>
        outsideCodeAndMath(normalizeMath(content || ''), (prose) => {
          // Extracted PDF text carries stray HTML that react-markdown would print literally.
          let out = prose.replace(/<br\s*\/?>/gi, ' ').replace(/<\/?(?:sup|sub)>/gi, '');
          out = out.replace(
            /\[(?:Page|P[aá]gina|p\.)\s*(\d+)(?:\s*[-–]\s*\d+)?(?:\s*[·•|,-]\s*([^\]]+))?\](?!\()/gi,
            (_m, page, sec) => `[Page ${page}${sec ? ` · ${sec.trim()}` : ''}](#folia-page-${page})`
          );
          if (linkRefs) {
            // "[7]" and "[4, 27, 28]"; reference numbers never start at zero, which spares intervals like "[0, 1]".
            out = out.replace(/(?<![[\w])\[([1-9]\d{0,2}(?:\s*,\s*[1-9]\d{0,2})*)\](?!\(|:)/g, (_m, list: string) => {
              const nums = list.split(/\s*,\s*/);
              return nums
                .map((n, i) => `[${i ? '' : '\\['}${n}${i === nums.length - 1 ? '\\]' : ''}](#folia-ref-${n})`)
                .join(', ');
            });
          }
          return out;
        }),
      [content, linkRefs]
    );

    const context = useMemo<RenderContext>(
      () => ({ source: processed, streaming, compact, onCitationClick, onRefNumberClick }),
      [processed, streaming, compact, onCitationClick, onRefNumberClick]
    );

    return (
      <MarkdownContext.Provider value={context}>
        <div className={`editorial-prose ${className}`}>
          <ReactMarkdown
            remarkPlugins={[remarkGfm, remarkMath]}
            rehypePlugins={[[rehypeKatex, { strict: false, throwOnError: false }]]}
            components={COMPONENTS}
          >
            {processed}
          </ReactMarkdown>
        </div>
      </MarkdownContext.Provider>
    );
  }
);

MarkdownRenderer.displayName = 'MarkdownRenderer';
