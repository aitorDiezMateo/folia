import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { BookMarked, ChevronLeft, ChevronRight, Crop, FlaskConical, Minus, Plus, Sigma, Sparkles, Table2 } from 'lucide-react';
import * as pdfjsLib from 'pdfjs-dist';
import pdfWorkerUrl from 'pdfjs-dist/build/pdf.worker.min.mjs?url';
import { api } from '../../services/api';
import { isMetadataOnly } from '../../services/paper';
import { scrollMotion } from '../../services/platform';
import { useFoliaStore } from '../../stores/useFoliaStore';
import type { Highlight, NormalizedRect, NotationEntry, Paper, PaperReference } from '../../types/folia';
import { AttachPdfButton } from '../common/AttachPdfButton';
import { Button, ConfirmDelete, ErrorNotice, IconButton, SkeletonLines } from '../common/ui';
import { CitationCard, type CitationLookup } from './CitationCard';
import { PdfPage, type PageClick, type SkimMark } from './PdfPage';
import { captureSelection, type SelectedPage } from './pdfText';

pdfjsLib.GlobalWorkerOptions.workerSrc = pdfWorkerUrl;

const HIGHLIGHT_COLORS = [
  { id: 'yellow', hex: '#FACC15' },
  { id: 'blue', hex: '#38BDF8' },
  { id: 'green', hex: '#4ADE80' },
  { id: 'rose', hex: '#FB7185' },
];

const MIN_ZOOM = 0.5;
const MAX_ZOOM = 3;
/** Fit-to-width stops growing here so a full-width stage does not blow the page up. */
const MAX_FIT = 1.6;

interface PageSize {
  width: number;
  height: number;
}

/** A point of interest in scroll-content coordinates; popovers anchored to it travel with the page. */
interface Anchor {
  x: number;
  top: number;
  bottom: number;
}

type Overlay =
  | { kind: 'selection'; anchor: Anchor; pages: SelectedPage[]; text: string }
  | { kind: 'citation'; anchor: Anchor; lookup: CitationLookup }
  | { kind: 'highlight'; anchor: Anchor; highlightId: string };

interface PdfViewerProps {
  paper: Paper;
  hidden: boolean;
  highlights: Highlight[];
  glossary: NotationEntry[];
  references: PaperReference[];
  skims: SkimMark[];
  onHighlightsChange: (update: (prev: Highlight[]) => Highlight[]) => void;
}

const NO_HIGHLIGHTS: Highlight[] = [];

/** The four highlighter inks. The target is larger than the dot. */
const HighlightInks: React.FC<{ current?: string; onPick: (hex: string) => void }> = ({ current, onPick }) => {
  const { t } = useTranslation();
  return (
    <div className="flex items-center">
      {HIGHLIGHT_COLORS.map((c) => (
        <button
          key={c.hex}
          type="button"
          aria-label={t(`reader.colors.${c.id}`)}
          aria-pressed={current === undefined ? undefined : current === c.hex}
          data-tip={t(`reader.colors.${c.id}`)}
          onClick={() => onPick(c.hex)}
          className={`press flex size-6 items-center justify-center rounded-md hover:bg-hover ${current === c.hex ? 'bg-active' : ''}`}
        >
          <span className="size-3.5 rounded-full" style={{ backgroundColor: c.hex }} />
        </button>
      ))}
    </div>
  );
};

export const PdfViewer: React.FC<PdfViewerProps> = ({
  paper,
  hidden,
  highlights,
  glossary,
  references,
  skims,
  onHighlightsChange,
}) => {
  const { t } = useTranslation();
  const activePdfPage = useFoliaStore((s) => s.activePdfPage);
  const jump = useFoliaStore((s) => s.pdfJump);
  const version = useFoliaStore((s) => s.pdfVersions[paper.id] || 0);
  const { jumpToPdfPage, setVisiblePdfPage, setVisualCrop, triggerCopilotAction, launchStudioLab, notify } = useFoliaStore.getState();

  const scrollRef = useRef<HTMLDivElement>(null);
  const contentRef = useRef<HTMLDivElement>(null);

  const [doc, setDoc] = useState<pdfjsLib.PDFDocumentProxy | null>(null);
  const [sizes, setSizes] = useState<PageSize[]>([]);
  const [failed, setFailed] = useState(false);
  const [attempt, setAttempt] = useState(0);

  const [paneWidth, setPaneWidth] = useState(0);
  const [zoom, setZoom] = useState<number | null>(null); // null = fit to width
  const [near, setNear] = useState<ReadonlySet<number>>(new Set([1]));
  const [flash, setFlash] = useState({ page: 0, token: 0 });
  const [pageDraft, setPageDraft] = useState<string | null>(null);
  const [cropMode, setCropMode] = useState(false);
  const [overlay, setOverlay] = useState<Overlay | null>(null);
  const [term, setTerm] = useState<{ entry: NotationEntry; anchor: Anchor } | null>(null);

  /* ----- Document ----- */

  useEffect(() => {
    let cancelled = false;
    setDoc(null);
    setSizes([]);
    setFailed(false);
    setOverlay(null);
    const task = pdfjsLib.getDocument({ url: api.pdfUrl(paper.id, version) });
    void (async () => {
      try {
        const pdf = await task.promise;
        const pages: PageSize[] = [];
        for (let n = 1; n <= pdf.numPages; n++) {
          const { width, height } = (await pdf.getPage(n)).getViewport({ scale: 1 });
          pages.push({ width, height });
        }
        if (cancelled) return;
        setSizes(pages);
        setDoc(pdf);
      } catch {
        if (!cancelled) setFailed(true);
      }
    })();
    return () => {
      cancelled = true;
      void task.destroy();
    };
  }, [paper.id, version, attempt]);

  /* ----- Fit to width ----- */

  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const measure = () => {
      if (el.clientWidth > 0) setPaneWidth(el.clientWidth); // zero while the stage is hidden
    };
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const numPages = sizes.length;
  const widest = useMemo(() => sizes.reduce((m, s) => Math.max(m, s.width), 0) || 612, [sizes]);
  const fitScale = Math.max(0.2, Math.min(MAX_FIT, (paneWidth - 32) / widest));
  const scale = zoom ?? fitScale;
  const ready = Boolean(doc) && paneWidth > 0;

  const [renderScale, setRenderScale] = useState(scale);
  useEffect(() => {
    const timer = setTimeout(() => setRenderScale(scale), 140);
    return () => clearTimeout(timer);
  }, [scale]);

  /* ----- Scroll position ----- */

  /** Where the reader is, as page + fraction, so it survives any change of scale. */
  const placeRef = useRef({ page: 1, fraction: 0 });
  /** Set while a programmatic scroll runs, so the pages it flies past are not reported as "current". */
  const travelRef = useRef<{ page: number; until: number } | null>(null);

  const travelling = useCallback(() => {
    if (travelRef.current && performance.now() >= travelRef.current.until) travelRef.current = null;
    return travelRef.current;
  }, []);

  const pageEl = useCallback(
    (page: number) => contentRef.current?.querySelector<HTMLElement>(`[data-page="${page}"]`) || null,
    []
  );
  const topOf = useCallback((el: HTMLElement) => {
    const scroller = scrollRef.current!;
    return el.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop;
  }, []);

  const scrollToPage = useCallback(
    (page: number, smooth: boolean) => {
      const scroller = scrollRef.current;
      const el = pageEl(page);
      if (!scroller || !el) return;
      const top = topOf(el) - 16;
      travelRef.current = { page, until: performance.now() + (smooth ? 1200 : 250) };
      placeRef.current = { page, fraction: 0 };
      const calm = scrollMotion() === 'auto';
      if (!smooth || calm) {
        scroller.scrollTo({ top });
        return;
      }
      // Cover long distances instantly and glide only the last stretch.
      const reach = scroller.clientHeight * 1.5;
      const distance = top - scroller.scrollTop;
      if (Math.abs(distance) > reach) scroller.scrollTop = top - Math.sign(distance) * reach;
      scroller.scrollTo({ top, behavior: 'smooth' });
    },
    [pageEl, topOf]
  );

  const handleScroll = () => {
    const scroller = scrollRef.current;
    if (!scroller || !scroller.clientWidth || travelling()) return;
    const edge = scroller.getBoundingClientRect().top;
    for (const el of contentRef.current?.querySelectorAll<HTMLElement>('[data-page]') || []) {
      const box = el.getBoundingClientRect();
      if (box.bottom > edge) {
        placeRef.current = { page: Number(el.dataset.page), fraction: (edge - box.top) / box.height };
        return;
      }
    }
  };

  useLayoutEffect(() => {
    const scroller = scrollRef.current;
    if (!scroller || !ready) return;
    const travel = travelling();
    if (travel) {
      scrollToPage(travel.page, false);
      return;
    }
    const { page, fraction } = placeRef.current;
    const el = pageEl(page);
    if (el) scroller.scrollTop = topOf(el) + fraction * el.offsetHeight;
  }, [scale, ready, pageEl, topOf, scrollToPage, travelling]);

  // Explicit navigation. Scrolling never bumps the token, so the two cannot chase each other.
  const handledJump = useRef(-1);
  useEffect(() => {
    if (!ready || hidden || handledJump.current === jump.token) return;
    const first = handledJump.current === -1;
    handledJump.current = jump.token;
    const page = Math.min(jump.page, numPages);
    scrollToPage(page, !first);
    if (!first || page > 1) setFlash((f) => ({ page, token: f.token + 1 }));
  }, [jump, ready, hidden, numPages, scrollToPage]);

  useEffect(() => {
    const scroller = scrollRef.current;
    const content = contentRef.current;
    if (!ready || !scroller || !content) return;
    const visibleHeight = new Map<number, number>();

    const nearObserver = new IntersectionObserver(
      (entries) => {
        if (!scroller.clientWidth) return;
        setNear((prev) => {
          const next = new Set(prev);
          entries.forEach((e) => {
            const page = Number((e.target as HTMLElement).dataset.page);
            if (e.isIntersecting) next.add(page);
            else next.delete(page);
          });
          return next;
        });
      },
      { root: scroller, rootMargin: '120% 0px' }
    );

    const visibleObserver = new IntersectionObserver(
      (entries) => {
        if (!scroller.clientWidth) return;
        entries.forEach((e) =>
          visibleHeight.set(Number((e.target as HTMLElement).dataset.page), e.intersectionRect.height)
        );
        let current = 0;
        let best = 0;
        visibleHeight.forEach((h, page) => {
          if (h > best + 1 || (Math.abs(h - best) <= 1 && h > 0 && page < current)) {
            best = h;
            current = page;
          }
        });
        if (!current) return;
        const travel = travelling();
        if (travel && current !== travel.page) return;
        travelRef.current = null;
        setVisiblePdfPage(paper.id, current);
      },
      { root: scroller, threshold: Array.from({ length: 21 }, (_, i) => i / 20) }
    );

    content.querySelectorAll('[data-page]').forEach((el) => {
      nearObserver.observe(el);
      visibleObserver.observe(el);
    });
    return () => {
      nearObserver.disconnect();
      visibleObserver.disconnect();
    };
  }, [ready, numPages, paper.id, setVisiblePdfPage, travelling]);

  /* ----- Overlays ----- */

  const toAnchor = useCallback((rect: DOMRect): Anchor => {
    const box = contentRef.current!.getBoundingClientRect();
    return { x: rect.left - box.left + rect.width / 2, top: rect.top - box.top, bottom: rect.bottom - box.top };
  }, []);

  useEffect(() => {
    // A drag may be released outside the page, so what counts is where it began.
    let beganOnPage = false;
    const onUp = () => {
      if (!beganOnPage) return;
      beganOnPage = false;
      // Let the browser settle the selection first.
      setTimeout(() => {
        if (!contentRef.current) return;
        const pages = captureSelection(contentRef.current);
        const text = pages.map((p) => p.text).join(' ');
        if (text.length < 2) return;
        const first = pages[0];
        const box = pageEl(first.page)!.getBoundingClientRect();
        const last = first.rects[first.rects.length - 1];
        const head = first.rects[0];
        if (!head || !last) return;
        const rect = new DOMRect(
          box.left + head.x * box.width,
          box.top + head.y * box.height,
          head.width * box.width,
          (last.y + last.height - head.y) * box.height
        );
        setTerm(null);
        setOverlay({ kind: 'selection', anchor: toAnchor(rect), pages, text });
      }, 0);
    };
    const dismiss = () => {
      // Blur first so an unsaved highlight note is committed before its popover unmounts.
      const focused = document.activeElement as HTMLElement | null;
      if (focused?.closest('[data-overlay]')) focused.blur();
      setOverlay(null);
    };
    const onDown = (e: PointerEvent) => {
      const onOverlay = Boolean((e.target as Element).closest?.('[data-overlay]'));
      beganOnPage = !onOverlay && Boolean(scrollRef.current?.contains(e.target as Node));
      if (!onOverlay) dismiss();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      dismiss();
      setCropMode(false);
    };
    document.addEventListener('pointerup', onUp);
    document.addEventListener('pointerdown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerup', onUp);
      document.removeEventListener('pointerdown', onDown);
      document.removeEventListener('keydown', onKey);
    };
  }, [pageEl, toAnchor]);

  const closeSelection = () => {
    setOverlay(null);
    document.getSelection()?.removeAllRanges();
  };

  const saveHighlight = async (color: string) => {
    if (overlay?.kind !== 'selection') return;
    const { pages } = overlay;
    closeSelection();
    try {
      const created = await Promise.all(
        pages.map((p) =>
          api.createHighlight(paper.id, { page_number: p.page, color, text: p.text, rects: p.rects })
        )
      );
      onHighlightsChange((prev) => [...prev, ...created]);
    } catch {
      notify(t('reader.highlightFailed'), 'error');
    }
  };

  const patchHighlight = async (id: string, patch: { color?: string; note?: string }) => {
    onHighlightsChange((prev) => prev.map((h) => (h.id === id ? { ...h, ...patch } : h)));
    try {
      await api.updateHighlight(id, patch);
    } catch {
      notify(t('reader.highlightFailed'), 'error');
    }
  };

  const removeHighlight = async (id: string) => {
    setOverlay(null);
    try {
      await api.deleteHighlight(id);
      onHighlightsChange((prev) => prev.filter((h) => h.id !== id));
    } catch {
      notify(t('app.requestFailed'), 'error');
    }
  };

  const handleTarget = useCallback(
    (target: PageClick, rect: DOMRect) => {
      const anchor = toAnchor(rect);
      setTerm(null);
      if (target.kind === 'highlight') {
        setOverlay({ kind: 'highlight', anchor, highlightId: target.highlight.id });
      } else {
        const raw = references.find((r) => r.number === target.refNumber)?.raw;
        setOverlay({ kind: 'citation', anchor, lookup: { refNumber: target.refNumber, raw } });
      }
    },
    [references, toAnchor]
  );

  const handleTerm = useCallback(
    (entry: NotationEntry | null, rect?: DOMRect) =>
      setTerm(entry && rect ? { entry, anchor: toAnchor(rect) } : null),
    [toAnchor]
  );

  const citeSelection = () => {
    if (overlay?.kind !== 'selection') return;
    const number = overlay.text.match(/^\[?\s*(\d{1,3})\s*\]?$|\[(\d{1,3})/);
    const refNumber = number ? Number(number[1] || number[2]) : undefined;
    const raw = references.find((r) => r.number === refNumber)?.raw || (refNumber ? undefined : overlay.text);
    setOverlay({ kind: 'citation', anchor: overlay.anchor, lookup: { refNumber, raw } });
  };

  const askAbout = (action: 'ask' | 'equation' | 'table') => {
    if (overlay?.kind !== 'selection') return;
    triggerCopilotAction(overlay.text, action);
    closeSelection();
  };

  const sendToStudio = () => {
    if (overlay?.kind !== 'selection') return;
    const pageNumber = overlay.pages[0]?.page || 1;
    launchStudioLab({
      kind: 'custom_lab',
      scope_type: 'crop',
      scope_ref: `p. ${pageNumber}`,
      crop: { imageBase64: '', text: overlay.text, pageNumber },
      prompt: t('studio.selectionPrompt', { page: pageNumber }),
    });
    closeSelection();
  };

  /* ----- Area crop ----- */

  const handleCrop = useCallback(
    async (pageNumber: number, rect: NormalizedRect) => {
      setCropMode(false);
      const size = sizes[pageNumber - 1];
      const el = pageEl(pageNumber);
      if (!doc || !size || !el) return;
      try {
        // Re-render just that region at high resolution rather than copying screen pixels.
        const region = { width: rect.width * size.width, height: rect.height * size.height };
        const cropScale = Math.min(4, Math.max(1.5, 1400 / region.width));
        const page = await doc.getPage(pageNumber);
        const canvas = document.createElement('canvas');
        canvas.width = Math.round(region.width * cropScale);
        canvas.height = Math.round(region.height * cropScale);
        await page.render({
          canvas,
          viewport: page.getViewport({
            scale: cropScale,
            offsetX: -rect.x * size.width * cropScale,
            offsetY: -rect.y * size.height * cropScale,
          }),
        }).promise;

        const box = el.getBoundingClientRect();
        const text = [...el.querySelectorAll<HTMLElement>('.textLayer span')]
          .filter((span) => {
            const r = span.getBoundingClientRect();
            const cx = ((r.left + r.right) / 2 - box.left) / box.width;
            const cy = ((r.top + r.bottom) / 2 - box.top) / box.height;
            return cx >= rect.x && cx <= rect.x + rect.width && cy >= rect.y && cy <= rect.y + rect.height;
          })
          .map((span) => span.textContent)
          .join(' ')
          .replace(/\s+/g, ' ')
          .trim();
        setVisualCrop({ imageBase64: canvas.toDataURL('image/png'), text, pageNumber });
      } catch {
        notify(t('reader.cropFailed'), 'error');
      }
    },
    [doc, sizes, pageEl, setVisualCrop, notify, t]
  );

  /* ----- Rendering ----- */

  const highlightsByPage = useMemo(() => {
    const map = new Map<number, Highlight[]>();
    highlights.forEach((h) => map.set(h.page_number, [...(map.get(h.page_number) || []), h]));
    return map;
  }, [highlights]);

  const changeZoom = (factor: number) =>
    setZoom(Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, Math.round(scale * factor * 100) / 100)));

  const place = (anchor: Anchor, width: number, estimatedHeight: number): React.CSSProperties => {
    const scroller = scrollRef.current;
    const left = scroller?.scrollLeft || 0;
    const available = Math.min(width, paneWidth - 16);
    const x = Math.min(Math.max(anchor.x - available / 2, left + 8), left + paneWidth - available - 8);
    const viewTop = scroller?.scrollTop || 0;
    const above = anchor.top - viewTop > estimatedHeight + 12;
    return above
      ? { left: x, width: available, top: anchor.top - 8, transform: 'translateY(-100%)' }
      : { left: x, width: available, top: anchor.bottom + 8 };
  };

  const openHighlight =
    overlay?.kind === 'highlight' ? highlights.find((h) => h.id === overlay.highlightId) || null : null;

  const commitPage = () => {
    const page = Number(pageDraft);
    setPageDraft(null);
    if (page >= 1 && page <= numPages) jumpToPdfPage(page);
  };

  return (
    <div className="group/pdf @container relative flex h-full min-h-0 flex-col bg-(--pdf-desk)">
      {isMetadataOnly(paper) && (
        <div className="flex shrink-0 items-center gap-3 border-b border-line bg-canvas px-4 py-2 text-[13px]">
          <span className="min-w-0 flex-1 text-ink-2">{t('reader.stubNotice')}</span>
          <AttachPdfButton paperId={paper.id} />
        </div>
      )}

      <div
        ref={scrollRef}
        onScroll={handleScroll}
        onWheel={() => {
          travelRef.current = null;
        }}
        tabIndex={0}
        role="region"
        aria-label={t('reader.pdf')}
        aria-busy={!doc && !failed}
        className="min-h-0 flex-1 overflow-auto [overflow-anchor:none] focus-visible:-outline-offset-2"
      >
        {failed ? (
          <div className="mx-auto max-w-lg px-5 pt-10">
            <ErrorNotice title={t('reader.pdfFailed')} />
            <div className="mt-3 flex items-center gap-2">
              <Button variant="outline" onClick={() => setAttempt((n) => n + 1)}>
                {t('app.retry')}
              </Button>
              <AttachPdfButton paperId={paper.id} />
            </div>
          </div>
        ) : !doc ? (
          <div className="px-4 pt-4" aria-hidden>
            <div className="mx-auto aspect-[1/1.41] w-full max-w-3xl bg-elevated px-[11%] pt-[12%] [box-shadow:var(--shadow-page)]">
              <div className="skeleton mx-auto h-5 w-3/4" />
              <div className="skeleton mx-auto mt-4 h-3 w-2/5" />
              <SkeletonLines lines={12} className="mt-12" />
            </div>
          </div>
        ) : (
          <div ref={contentRef} className="relative flex w-max min-w-full flex-col gap-5 px-4 pb-24 pt-4">
            {sizes.map((size, i) => {
              const page = i + 1;
              return (
                <PdfPage
                  key={page}
                  pdf={doc}
                  pageNumber={page}
                  width={size.width}
                  height={size.height}
                  scale={scale}
                  renderScale={renderScale}
                  active={near.has(page)}
                  cropMode={cropMode}
                  flashToken={flash.page === page ? flash.token : 0}
                  highlights={highlightsByPage.get(page) || NO_HIGHLIGHTS}
                  glossary={glossary}
                  skims={skims}
                  lastRef={references.length || 200}
                  onTarget={handleTarget}
                  onTerm={handleTerm}
                  onCrop={handleCrop}
                />
              );
            })}

            {overlay?.kind === 'selection' && (
              <div data-overlay className="absolute z-panel" style={place(overlay.anchor, 500, 44)}>
                <div
                  role="toolbar"
                  aria-label={t('reader.selectionTools')}
                  onMouseDown={(e) => e.preventDefault()}
                  className="fade-up mx-auto flex w-fit max-w-full items-center rounded-lg bg-elevated p-1 shadow-float"
                >
                  <HighlightInks onPick={(hex) => void saveHighlight(hex)} />
                  <span className="mx-1 h-4 w-px bg-line-strong" />
                  <Button
                    size="sm"
                    className="text-ink"
                    icon={<Sparkles className="size-3.5 text-accent" />}
                    onClick={() => askAbout('ask')}
                  >
                    {t('reader.askSelection')}
                  </Button>
                  <Button
                    size="sm"
                    title={t('reader.breakdownEq')}
                    aria-label={paneWidth > 520 ? undefined : t('reader.breakdownEq')}
                    icon={<Sigma className="size-3.5" />}
                    onClick={() => askAbout('equation')}
                  >
                    {paneWidth > 520 && t('reader.equation')}
                  </Button>
                  <Button
                    size="sm"
                    title={t('reader.translateTable')}
                    aria-label={paneWidth > 520 ? undefined : t('reader.translateTable')}
                    icon={<Table2 className="size-3.5" />}
                    onClick={() => askAbout('table')}
                  >
                    {paneWidth > 520 && t('reader.tableFig')}
                  </Button>
                  <Button
                    size="sm"
                    title={t('reader.citationLookup')}
                    aria-label={paneWidth > 520 ? undefined : t('reader.citationLookup')}
                    icon={<BookMarked className="size-3.5" />}
                    onClick={citeSelection}
                  >
                    {paneWidth > 520 && t('reader.citeRef')}
                  </Button>
                  <Button
                    size="sm"
                    title={t('studio.sendToStudio')}
                    aria-label={paneWidth > 520 ? undefined : t('studio.sendToStudio')}
                    icon={<FlaskConical className="size-3.5" />}
                    onClick={sendToStudio}
                  >
                    {paneWidth > 520 && t('reader.studio')}
                  </Button>
                </div>
              </div>
            )}

            {overlay?.kind === 'citation' && (
              <div data-overlay className="absolute z-panel" style={place(overlay.anchor, 380, 240)}>
                <div className="fade-up rounded-lg bg-elevated shadow-float">
                  <CitationCard paperId={paper.id} lookup={overlay.lookup} onClose={() => setOverlay(null)} />
                </div>
              </div>
            )}

            {overlay?.kind === 'highlight' && openHighlight && (
              <div data-overlay className="absolute z-panel" style={place(overlay.anchor, 288, 120)}>
                <div className="fade-up rounded-lg bg-elevated p-2.5 shadow-float">
                  <textarea
                    key={openHighlight.id}
                    rows={2}
                    defaultValue={openHighlight.note}
                    placeholder={t('reader.highlightNote')}
                    aria-label={t('reader.highlightNote')}
                    onBlur={(e) => {
                      const note = e.target.value.trim();
                      if (note !== openHighlight.note) void patchHighlight(openHighlight.id, { note });
                    }}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey) {
                        e.preventDefault();
                        e.currentTarget.blur();
                        setOverlay(null);
                      }
                    }}
                    className="field-sizing-content block max-h-40 w-full resize-none bg-transparent px-1 text-[13px] leading-relaxed"
                  />
                  <div className="mt-1.5 flex items-center gap-1">
                    <HighlightInks
                      current={openHighlight.color}
                      onPick={(color) => void patchHighlight(openHighlight.id, { color })}
                    />
                    <IconButton
                      label={t('reader.askSelection')}
                      className="ml-auto"
                      onClick={() => {
                        triggerCopilotAction(openHighlight.text, 'ask');
                        setOverlay(null);
                      }}
                    >
                      <Sparkles className="size-3.5" />
                    </IconButton>
                    <ConfirmDelete
                      label={t('reader.deleteHighlight')}
                      confirmLabel={t('library.confirmDelete')}
                      onConfirm={() => void removeHighlight(openHighlight.id)}
                    />
                  </div>
                </div>
              </div>
            )}

            {term && !overlay && (
              <div className="pointer-events-none absolute z-panel" style={place(term.anchor, 270, 90)}>
                <div className="fade-up mx-auto w-fit rounded-lg bg-elevated px-3 py-2 text-[13px] leading-snug shadow-float">
                  <span className="font-mono font-medium text-accent">{term.entry.symbol}</span>
                  <span className="ml-2 font-medium">{term.entry.name}</span>
                  <p className="mt-0.5 text-ink-2">{term.entry.definition}</p>
                </div>
              </div>
            )}
          </div>
        )}
      </div>

      {cropMode && (
        <div className="fade-up pointer-events-none absolute inset-x-0 top-3 z-panel flex justify-center px-4">
          <span className="rounded-md bg-ink px-3 py-1.5 text-center text-xs text-canvas">
            {t('reader.cropHint')}
          </span>
        </div>
      )}

      {doc && (
        <div className="pointer-events-none absolute inset-x-0 bottom-4 z-panel flex justify-center px-4">
          <div className="pointer-events-auto flex select-none items-center rounded-lg bg-elevated/90 p-1 group-has-[.textLayer.selecting]/pdf:pointer-events-none text-xs tabular-nums shadow-float backdrop-blur-md">
            <IconButton
              label={t('reader.prevPage')}
              disabled={activePdfPage <= 1}
              onClick={() => jumpToPdfPage(activePdfPage - 1)}
            >
              <ChevronLeft className="size-4" />
            </IconButton>
            <label className="flex items-center text-ink-2">
              <input
                value={pageDraft ?? String(Math.min(activePdfPage, numPages))}
                inputMode="numeric"
                aria-label={t('reader.goToPage')}
                onFocus={(e) => {
                  setPageDraft(String(activePdfPage));
                  requestAnimationFrame(() => e.target.select());
                }}
                onChange={(e) => setPageDraft(e.target.value.replace(/\D/g, ''))}
                onBlur={commitPage}
                onKeyDown={(e) => e.key === 'Enter' && e.currentTarget.blur()}
                className="w-6 rounded bg-transparent text-right font-medium text-ink focus:bg-hover"
              />
              <span className="whitespace-nowrap px-1">/ {numPages}</span>
            </label>
            <IconButton
              label={t('reader.nextPage')}
              disabled={activePdfPage >= numPages}
              onClick={() => jumpToPdfPage(activePdfPage + 1)}
            >
              <ChevronRight className="size-4" />
            </IconButton>
            <span className="mx-1 h-4 w-px bg-line-strong" />
            <IconButton
              label={t('reader.zoomOut')}
              disabled={scale <= MIN_ZOOM}
              onClick={() => changeZoom(1 / 1.15)}
            >
              <Minus className="size-3.5" />
            </IconButton>
            <button
              type="button"
              data-tip={zoom === null ? t('reader.actualSize') : t('reader.fitWidth')}
              onClick={() => setZoom(zoom === null ? 1 : null)}
              className="press h-7 min-w-10 rounded-md px-1 text-ink-2 hover:bg-hover hover:text-ink"
            >
              {zoom === null ? t('reader.fit') : `${Math.round(scale * 100)}%`}
            </button>
            <IconButton
              label={t('reader.zoomIn')}
              disabled={scale >= MAX_ZOOM}
              onClick={() => changeZoom(1.15)}
            >
              <Plus className="size-3.5" />
            </IconButton>
            <span className="mx-1 h-4 w-px bg-line-strong" />
            <button
              type="button"
              aria-pressed={cropMode}
              aria-label={t('reader.cropArea')}
              data-tip={t('reader.cropHint')}
              onClick={() => setCropMode((v) => !v)}
              className={`press flex h-7 items-center gap-1.5 rounded-md px-2.5 font-medium ${
                cropMode ? 'bg-accent-solid text-white' : 'text-ink-2 hover:bg-hover hover:text-ink'
              }`}
            >
              <Crop className="size-3.5" />
              <span className="hidden @[340px]:inline @[560px]:hidden">{t('reader.crop')}</span>
              <span className="hidden @[560px]:inline">{t('reader.cropArea')}</span>
            </button>
          </div>
        </div>
      )}
    </div>
  );
};
