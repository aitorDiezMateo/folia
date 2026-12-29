import { show } from '../components/copilot/stepPlayer';
import type {
  AlgorithmSpecData,
  AlgorithmTraceData,
  ReviewerAuditData,
  StudioArtifactKind,
} from '../types/folia';

export type ExportFormat = 'html' | 'svg' | 'md' | 'json';

const FORMATS: Record<StudioArtifactKind, ExportFormat[]> = {
  custom_lab: ['html', 'json'],
  micro_sim: ['html', 'json'],
  architecture: ['svg', 'json'],
  prereq: ['svg', 'json'],
  table_chart: ['svg', 'json'],
  algorithm: ['md', 'json'],
  algorithm_spec: ['md', 'json'],
  reviewer2: ['md', 'json'],
};

/** Formats a kind can be saved as, the most useful first. */
export const exportFormats = (kind: StudioArtifactKind): ExportFormat[] => FORMATS[kind] || ['json'];

const MIME: Record<ExportFormat, string> = {
  html: 'text/html',
  svg: 'image/svg+xml',
  md: 'text/markdown',
  json: 'application/json',
};

const slugify = (title: string): string =>
  title
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .slice(0, 60)
    .replace(/^-+|-+$/g, '') || 'artifact';

function download(name: string, content: string, format: ExportFormat) {
  const url = URL.createObjectURL(new Blob([content], { type: `${MIME[format]};charset=utf-8` }));
  const a = document.createElement('a');
  a.href = url;
  a.download = `${name}.${format}`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ---------- Text formats ---------- */

const escapeHtml = (text: string) => text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');

/** Labs may arrive as a bare fragment; a saved file needs a document around it. */
function standaloneHtml(title: string, code: string): string {
  if (/<html[\s>]/i.test(code)) return /^\s*<!doctype/i.test(code) ? code : `<!doctype html>\n${code}`;
  return `<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>${escapeHtml(title)}</title>
</head>
<body>
${code}
</body>
</html>
`;
}

const cell = (value: unknown) => show(value ?? '').replace(/\|/g, '\\|').replace(/\s*\n\s*/g, ' ');

const row = (cells: unknown[]) => `| ${cells.map(cell).join(' | ')} |`;

function algorithmMarkdown(title: string, data: AlgorithmTraceData): string {
  const names = [...new Set(data.iterations.flatMap((it) => Object.keys(it.variables || {})))];
  const head = ['Step', 'Line', ...names, 'Explanation'];
  return [
    `# ${title}`,
    data.toy_input && `Input: \`${data.toy_input}\``,
    '## Pseudocode',
    `\`\`\`text\n${data.pseudocode_lines
      .map((line, i) => `${String(i + 1).padStart(2)}: ${line.replace(/^\s*\d+:\s?/, '')}`)
      .join('\n')}\n\`\`\``,
    '## Variable trace',
    [
      row(head),
      row(head.map(() => '---')),
      ...data.iterations.map((it) =>
        row([it.step, it.active_line, ...names.map((n) => it.variables?.[n]), it.explanation])
      ),
    ].join('\n'),
  ]
    .filter(Boolean)
    .join('\n\n')
    .concat('\n');
}

function reviewMarkdown(title: string, data: ReviewerAuditData): string {
  const list = (heading: string, items?: string[]) =>
    items?.length ? `## ${heading}\n\n${items.map((item) => `- ${item}`).join('\n')}` : '';
  const claims = data.claim_vs_evidence || [];
  return [
    `# ${title}`,
    `## Verdict\n\n${data.overall_verdict}`,
    claims.length &&
      [
        '## Claims against evidence\n',
        row(['Claim', 'Evidence', 'Support', 'Critique', 'Page']),
        row(['---', '---', '---', '---', '---']),
        ...claims.map((c) => row([c.claim, c.evidence, c.alignment, c.critique, c.page_number])),
      ].join('\n'),
    list('Hidden limitations', data.hidden_limitations),
    list('Reproducibility gaps', data.reproducibility_gaps),
    list('Questions for the authors', data.questions_for_authors),
  ]
    .filter(Boolean)
    .join('\n\n')
    .concat('\n');
}

/* ---------- SVG ---------- */

const NS = 'http://www.w3.org/2000/svg';
const MARGIN = 24;

function make(tag: string, attrs: Record<string, string | number>, text?: string): SVGElement {
  const el = document.createElementNS(NS, tag);
  Object.entries(attrs).forEach(([name, value]) =>
    el.setAttribute(name, typeof value === 'number' ? String(Math.round(value * 100) / 100) : value)
  );
  if (text !== undefined) el.textContent = text;
  return el;
}

interface Frame {
  left: number;
  top: number;
  scale: number;
}

/** Redraws HTML text as SVG text, keeping the line breaks the browser chose. */
function drawText(root: Element, frame: Frame, into: Element) {
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const range = document.createRange();
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    const parent = node.parentElement;
    const content = node.textContent || '';
    if (!parent || !content.trim()) continue;
    const box = parent.getBoundingClientRect();
    const style = getComputedStyle(parent);
    const lines: Array<{ top: number; left: number; height: number; words: string[] }> = [];
    for (const match of content.matchAll(/\S+/g)) {
      range.setStart(node, match.index);
      range.setEnd(node, match.index + match[0].length);
      const rect = range.getBoundingClientRect();
      if (rect.top >= box.bottom - 1) break; // clamped away on screen
      const line = lines[lines.length - 1];
      if (line && Math.abs(line.top - rect.top) < 2) line.words.push(match[0]);
      else lines.push({ top: rect.top, left: rect.left, height: rect.height, words: [match[0]] });
    }
    lines.forEach((line) =>
      into.append(
        make(
          'text',
          {
            x: (line.left - frame.left) / frame.scale,
            y: (line.top - frame.top + line.height * 0.79) / frame.scale,
            fill: style.color,
            'font-family': style.fontFamily,
            'font-size': parseFloat(style.fontSize),
            'font-weight': style.fontWeight,
          },
          line.words.join(' ')
        )
      )
    );
  }
}

function finish(content: SVGElement, box: { x: number; y: number; width: number; height: number }): string {
  const x = box.x - MARGIN;
  const y = box.y - MARGIN;
  const width = box.width + MARGIN * 2;
  const height = box.height + MARGIN * 2;
  const svg = make('svg', { xmlns: NS, width, height, viewBox: [x, y, width, height].map(Math.round).join(' ') });
  const background = getComputedStyle(document.documentElement).getPropertyValue('--bg-canvas').trim() || '#ffffff';
  svg.append(make('rect', { x, y, width, height, fill: background }), content);
  return new XMLSerializer().serializeToString(svg);
}

/** React Flow draws its cards in HTML, so the diagram is rebuilt from what is on screen. */
function flowSvg(viewport: Element): string | null {
  const nodes = [...viewport.querySelectorAll<HTMLElement>('.react-flow__node')];
  if (!nodes.length || !nodes[0].offsetWidth) return null;
  const origin = viewport.getBoundingClientRect();
  const frame: Frame = {
    left: origin.left,
    top: origin.top,
    scale: nodes[0].getBoundingClientRect().width / nodes[0].offsetWidth,
  };
  const at = (rect: DOMRect) => ({
    x: (rect.left - frame.left) / frame.scale,
    y: (rect.top - frame.top) / frame.scale,
    width: rect.width / frame.scale,
    height: rect.height / frame.scale,
  });
  const group = make('g', {});
  const bounds = { left: Infinity, top: Infinity, right: -Infinity, bottom: -Infinity };
  const cover = (b: { x: number; y: number; width: number; height: number }) => {
    bounds.left = Math.min(bounds.left, b.x);
    bounds.top = Math.min(bounds.top, b.y);
    bounds.right = Math.max(bounds.right, b.x + b.width);
    bounds.bottom = Math.max(bounds.bottom, b.y + b.height);
  };

  viewport.querySelectorAll<SVGPathElement>('path.react-flow__edge-path').forEach((path) => {
    const style = getComputedStyle(path);
    const length = path.getTotalLength();
    cover(path.getBBox());
    group.append(
      make('path', {
        d: path.getAttribute('d') || '',
        fill: 'none',
        stroke: style.stroke,
        'stroke-width': parseFloat(style.strokeWidth) || 1.25,
      })
    );
    if (length < 1) return;
    const tip = path.getPointAtLength(length);
    const before = path.getPointAtLength(Math.max(0, length - 6));
    const angle = Math.atan2(tip.y - before.y, tip.x - before.x);
    const wing = (side: number) =>
      `${(tip.x - 8 * Math.cos(angle + side * 0.45)).toFixed(1)},${(tip.y - 8 * Math.sin(angle + side * 0.45)).toFixed(1)}`;
    group.append(
      make('polygon', { points: `${tip.x.toFixed(1)},${tip.y.toFixed(1)} ${wing(1)} ${wing(-1)}`, fill: style.stroke })
    );
  });

  nodes.forEach((node) => {
    const card = node.firstElementChild || node;
    const style = getComputedStyle(card);
    const box = at(card.getBoundingClientRect());
    cover(box);
    group.append(
      make('rect', {
        ...box,
        rx: parseFloat(style.borderRadius) || 8,
        fill: style.backgroundColor,
        stroke: style.borderTopColor,
        'stroke-width': 1,
      })
    );
    drawText(card, frame, group);
  });

  viewport.querySelectorAll('.react-flow__edge-textwrapper').forEach((label) => {
    const text = label.querySelector('text');
    if (!text) return;
    const box = at(text.getBoundingClientRect());
    const back = label.querySelector('rect');
    group.append(make('rect', { ...box, fill: back ? getComputedStyle(back).fill : 'none' }));
    const style = getComputedStyle(text);
    group.append(
      make(
        'text',
        {
          x: box.x,
          y: box.y + box.height * 0.79,
          fill: style.fill,
          'font-family': style.fontFamily,
          'font-size': parseFloat(style.fontSize),
        },
        text.textContent || ''
      )
    );
  });

  return finish(group, {
    x: bounds.left,
    y: bounds.top,
    width: bounds.right - bounds.left,
    height: bounds.bottom - bounds.top,
  });
}

const PAINT = [
  'fill',
  'stroke',
  'stroke-width',
  'stroke-dasharray',
  'opacity',
  'fill-opacity',
  'font-family',
  'font-size',
  'font-weight',
  'text-anchor',
];

/** A chart is already SVG, but its colours live in CSS variables and its legend in HTML. */
function chartSvg(wrappers: HTMLElement[]): string | null {
  const group = make('g', {});
  let y = 0;
  let width = 0;
  wrappers.forEach((wrapper) => {
    const source = wrapper.querySelector<SVGSVGElement>(':scope > svg');
    if (!source) return;
    const box = wrapper.getBoundingClientRect();
    if (!box.width) return;
    const caption = wrapper.closest('figure')?.querySelector('figcaption');
    if (caption) {
      const style = getComputedStyle(caption);
      group.append(
        make(
          'text',
          { x: 0, y: y + 13, fill: style.color, 'font-family': style.fontFamily, 'font-size': 13, 'font-weight': 600 },
          caption.textContent || ''
        )
      );
      y += 28;
    }
    const copy = source.cloneNode(true) as SVGSVGElement;
    const live = [source, ...source.querySelectorAll('*')];
    [copy, ...copy.querySelectorAll('*')].forEach((el, i) => {
      const style = getComputedStyle(live[i]);
      PAINT.forEach((name) => el.setAttribute(name, style.getPropertyValue(name)));
      el.removeAttribute('style');
      el.removeAttribute('class');
    });
    copy.setAttribute('x', '0');
    copy.setAttribute('y', String(y));
    copy.setAttribute('width', String(box.width));
    copy.setAttribute('height', String(box.height));
    group.append(copy);

    const legend = wrapper.querySelector('.recharts-legend-wrapper');
    if (legend) {
      const frame: Frame = { left: box.left, top: box.top - y, scale: 1 };
      legend.querySelectorAll('.recharts-symbols').forEach((icon) => {
        const mark = icon.getBoundingClientRect();
        group.append(
          make('circle', {
            cx: mark.left + mark.width / 2 - frame.left,
            cy: mark.top + mark.height / 2 - frame.top,
            r: 4,
            fill: getComputedStyle(icon).fill,
          })
        );
      });
      drawText(legend, frame, group);
    }
    y += box.height + 28;
    width = Math.max(width, box.width);
  });
  return width ? finish(group, { x: 0, y: 0, width, height: y - 28 }) : null;
}

/** The diagram or chart currently drawn inside `root`, with every colour resolved. */
function svgFrom(root: Element | null | undefined): string | null {
  const viewport = root?.querySelector('.react-flow__viewport');
  if (viewport) return flowSvg(viewport);
  const charts = root ? [...root.querySelectorAll<HTMLElement>('.recharts-wrapper')] : [];
  return charts.length ? chartSvg(charts) : null;
}

function algorithmSpecMarkdown(title: string, data: AlgorithmSpecData): string {
  return [
    `# ${data.algorithm_name || title}`,
    data.summary,
    data.problem_formulation && `## Problem formulation\n\n${data.problem_formulation}`,
    data.equations?.length
      ? `## Equations\n\n${data.equations.map((e) => `- ${e.latex}${e.meaning ? ` — ${e.meaning}` : ''}`).join('\n')}`
      : '',
    data.hyperparameters?.length
      ? `## Hyperparameters\n\n${[
          row(['Parameter', 'Value', 'Note']),
          row(['---', '---', '---']),
          ...data.hyperparameters.map((h) => row([h.name, h.value, h.source_note || h.range || ''])),
        ].join('\n')}`
      : '',
    data.python_skeleton && `## Python skeleton\n\n\`\`\`python\n${data.python_skeleton}\n\`\`\``,
    data.validation_tests?.length
      ? `## Validation checks\n\n${data.validation_tests.map((v) => `- ${v}`).join('\n')}`
      : '',
  ]
    .filter(Boolean)
    .join('\n\n')
    .concat('\n');
}

/* ---------- Entry point ---------- */

/** Saves a Studio visual to disk. A diagram that is not on screen falls back to its JSON. */
export function exportArtifact(options: {
  kind: StudioArtifactKind;
  title: string;
  data: Record<string, any>;
  format: ExportFormat;
  /** Element that holds the rendered visual; needed for `svg`. */
  root?: Element | null;
}) {
  const { kind, title, data, format, root } = options;
  const name = slugify(title);
  if (format === 'html' && data.html_code) return download(name, standaloneHtml(title, data.html_code), 'html');
  if (format === 'md') {
    const md =
      kind === 'reviewer2'
        ? reviewMarkdown(title, data as ReviewerAuditData)
        : kind === 'algorithm_spec'
          ? algorithmSpecMarkdown(title, data as AlgorithmSpecData)
          : algorithmMarkdown(title, data as AlgorithmTraceData);
    return download(name, md, 'md');
  }
  if (format === 'svg') {
    const svg = svgFrom(root);
    if (svg) return download(name, svg, 'svg');
  }
  download(name, JSON.stringify(data, null, 2), 'json');
}
