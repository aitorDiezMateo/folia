import type { NormalizedRect, NotationEntry } from '../../types/folia';

/* ---------- Page text model ---------- */

interface Segment {
  node: Text;
  start: number;
  end: number;
}

/** The page's text as one string, with a way back from any offset to the DOM node that shows it. */
export interface PageText {
  text: string;
  segments: Segment[];
}

export function buildPageText(layer: HTMLElement): PageText {
  const segments: Segment[] = [];
  let text = '';
  const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT);
  for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
    if (!node.data) continue;
    segments.push({ node, start: text.length, end: text.length + node.data.length });
    text += `${node.data}\n`;
  }
  return { text, segments };
}

interface PxRect {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

/** Join the per-word boxes the browser reports into one box per visual line. */
function mergeLines(rects: PxRect[]): PxRect[] {
  const sorted = rects
    .filter((r) => r.right - r.left > 0.5 && r.bottom - r.top > 0.5)
    .sort((a, b) => a.top - b.top || a.left - b.left);
  const out: PxRect[] = [];
  for (const r of sorted) {
    const height = r.bottom - r.top;
    const line = out.find((o) => {
      const overlap = Math.min(o.bottom, r.bottom) - Math.max(o.top, r.top);
      const gap = Math.max(r.left - o.right, o.left - r.right);
      return overlap > 0.5 * Math.min(height, o.bottom - o.top) && gap < height * 1.1;
    });
    if (line) {
      line.left = Math.min(line.left, r.left);
      line.top = Math.min(line.top, r.top);
      line.right = Math.max(line.right, r.right);
      line.bottom = Math.max(line.bottom, r.bottom);
    } else out.push({ left: r.left, top: r.top, right: r.right, bottom: r.bottom });
  }
  return out;
}

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

function normalize(rects: PxRect[], page: HTMLElement): NormalizedRect[] {
  const box = page.getBoundingClientRect();
  if (!box.width || !box.height) return [];
  return mergeLines(rects).map((r) => {
    const x = clamp01((r.left - box.left) / box.width);
    const y = clamp01((r.top - box.top) / box.height);
    return {
      x,
      y,
      width: clamp01((r.right - box.left) / box.width) - x,
      height: clamp01((r.bottom - box.top) / box.height) - y,
    };
  });
}

function rectsFor(model: PageText, page: HTMLElement, from: number, to: number): NormalizedRect[] {
  const rects: PxRect[] = [];
  const range = document.createRange();
  for (const seg of model.segments) {
    if (seg.end <= from || seg.start >= to) continue;
    range.setStart(seg.node, Math.max(0, from - seg.start));
    range.setEnd(seg.node, Math.min(seg.node.data.length, to - seg.start));
    rects.push(...range.getClientRects());
  }
  return normalize(rects, page);
}

/** Locate a quote on the page, ignoring whitespace, punctuation and line-break hyphens. */
export function locateQuote(model: PageText, page: HTMLElement, quote: string): NormalizedRect[] {
  const compact = (s: string) => s.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '');
  const needle = compact(quote);
  if (needle.length < 12) return [];
  let hay = '';
  const offsets: number[] = [];
  for (let i = 0; i < model.text.length; i++) {
    const c = compact(model.text[i]);
    if (c) {
      hay += c;
      for (let k = 0; k < c.length; k++) offsets.push(i);
    }
  }
  // Generated quotes are sometimes trimmed or paraphrased near the end, so match on a prefix too.
  for (const probe of [needle, needle.slice(0, 60), needle.slice(0, 32)]) {
    if (probe.length < 12) break;
    const at = hay.indexOf(probe);
    if (at !== -1) return rectsFor(model, page, offsets[at], offsets[at + probe.length - 1] + 1);
  }
  return [];
}

/* ---------- Interactive targets inside the text ---------- */

export type PageTarget =
  | { kind: 'ref'; refNumber: number; rects: NormalizedRect[] }
  | { kind: 'term'; entry: NotationEntry; rects: NormalizedRect[] };

const CITATION = /\[\s*\d{1,3}(?:\s*[,;–-]\s*\d{1,3})*\s*\]/g;

/** `lastRef` is the length of the bibliography; it keeps intervals such as `[0, 512]` from looking like citations. */
export function findTargets(
  model: PageText,
  page: HTMLElement,
  glossary: NotationEntry[],
  lastRef: number
): PageTarget[] {
  const targets: PageTarget[] = [];

  for (const match of model.text.matchAll(CITATION)) {
    const numbers = [...match[0].matchAll(/\d+/g)];
    if (!numbers.every((n) => Number(n[0]) >= 1 && Number(n[0]) <= lastRef)) continue;
    for (const n of numbers) {
      // A lone `[7]` is easier to hit with its brackets included.
      const from = numbers.length === 1 ? match.index : match.index + n.index;
      const to = numbers.length === 1 ? from + match[0].length : from + n[0].length;
      targets.push({ kind: 'ref', refNumber: Number(n[0]), rects: rectsFor(model, page, from, to) });
    }
  }

  for (const entry of glossary) {
    const symbol = entry.symbol?.trim();
    if (!symbol || symbol.length < 2) continue;
    const escaped = symbol.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    const pattern = new RegExp(`(?<![\\p{L}\\p{N}])${escaped}(?![\\p{L}\\p{N}])`, 'gu');
    let count = 0;
    for (const match of model.text.matchAll(pattern)) {
      if (++count > 12) break;
      targets.push({ kind: 'term', entry, rects: rectsFor(model, page, match.index, match.index + match[0].length) });
    }
  }
  return targets;
}

/** Hit test in page fractions, with a little slack because superscripts and digits are small. */
export function hits(rects: NormalizedRect[], x: number, y: number, slack = 0.003): boolean {
  return rects.some(
    (r) => x >= r.x - slack && x <= r.x + r.width + slack && y >= r.y - slack && y <= r.y + r.height + slack
  );
}

/* ---------- Selection ---------- */

export interface SelectedPage {
  page: number;
  text: string;
  rects: NormalizedRect[];
}

/** Read the live selection as text plus normalized boxes, split by page. */
export function captureSelection(root: HTMLElement): SelectedPage[] {
  const selection = document.getSelection();
  if (!selection || selection.isCollapsed || !selection.rangeCount) return [];
  const range = selection.getRangeAt(0);
  if (!range.intersectsNode(root)) return [];

  const pages: SelectedPage[] = [];
  root.querySelectorAll<HTMLElement>('[data-page]').forEach((page) => {
    const layer = page.querySelector<HTMLElement>('.textLayer');
    if (!layer || !range.intersectsNode(layer)) return;
    const rects: PxRect[] = [];
    let text = '';
    let lastBottom: number | null = null;
    const walker = document.createTreeWalker(layer, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode() as Text | null; node; node = walker.nextNode() as Text | null) {
      if (!range.intersectsNode(node)) continue;
      const part = document.createRange();
      part.setStart(node, node === range.startContainer ? range.startOffset : 0);
      part.setEnd(node, node === range.endContainer ? range.endOffset : node.data.length);
      const piece = part.toString();
      if (!piece) continue;
      const boxes = [...part.getClientRects()];
      rects.push(...boxes);
      const bottom: number | null = boxes[0]?.bottom ?? lastBottom;
      const newLine = lastBottom !== null && bottom !== null && Math.abs(bottom - lastBottom) > 3;
      if (newLine && /[\p{L}]-$/u.test(text)) text = text.slice(0, -1);
      else if (newLine && !/\s$/.test(text)) text += ' ';
      text += piece;
      lastBottom = bottom;
    }
    text = text.replace(/\s+/g, ' ').trim();
    if (text) pages.push({ page: Number(page.dataset.page), text, rects: normalize(rects, page) });
  });
  return pages;
}

/**
 * Absolutely positioned text makes a drag through blank space select everything after it. PDF.js solves this
 * by moving an inert end marker next to the caret while dragging; this is the same technique.
 */
const guarded = new Map<HTMLElement, HTMLElement>();
let previousRange: Range | null = null;

function resetGuard(layer: HTMLElement, marker: HTMLElement) {
  layer.append(marker);
  marker.style.userSelect = '';
  layer.classList.remove('selecting');
}

function onPointerUp() {
  guarded.forEach((marker, layer) => resetGuard(layer, marker));
}

function onSelectionChange() {
  const selection = document.getSelection();
  if (!selection?.rangeCount || selection.isCollapsed) {
    onPointerUp();
    return;
  }
  const range = selection.getRangeAt(0);
  guarded.forEach((marker, layer) => {
    if (range.intersectsNode(layer)) layer.classList.add('selecting');
    else resetGuard(layer, marker);
  });

  const movedStart =
    previousRange !== null &&
    (range.compareBoundaryPoints(Range.END_TO_END, previousRange) === 0 ||
      range.compareBoundaryPoints(Range.START_TO_END, previousRange) === 0);
  let anchor: Node | null = movedStart ? range.startContainer : range.endContainer;
  if (anchor.nodeType === Node.TEXT_NODE) anchor = anchor.parentNode;
  const layer = (anchor as Element | null)?.closest?.<HTMLElement>('.textLayer');
  const marker = layer && guarded.get(layer);
  if (marker && anchor && anchor !== layer && anchor !== marker) {
    marker.style.userSelect = 'text';
    anchor.parentNode?.insertBefore(marker, movedStart ? anchor : anchor.nextSibling);
  }
  previousRange = range.cloneRange();
}

export function guardSelection(layer: HTMLElement): () => void {
  const marker = document.createElement('div');
  marker.className = 'endOfContent';
  layer.append(marker);
  if (!guarded.size) {
    document.addEventListener('selectionchange', onSelectionChange);
    document.addEventListener('pointerup', onPointerUp);
  }
  guarded.set(layer, marker);
  return () => {
    guarded.delete(layer);
    if (!guarded.size) {
      document.removeEventListener('selectionchange', onSelectionChange);
      document.removeEventListener('pointerup', onPointerUp);
    }
  };
}
