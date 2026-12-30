import React, { useEffect, useMemo, useRef, useState } from 'react';
import * as pdfjsLib from 'pdfjs-dist';
import type { Highlight, NormalizedRect, NotationEntry } from '../../types/folia';
import {
  buildPageText,
  findTargets,
  guardSelection,
  hits,
  locateQuote,
  type PageTarget,
  type PageText,
} from './pdfText';

export interface SkimMark {
  color: string;
  label: string;
  text: string;
  page: number;
}

export type PageClick = { kind: 'ref'; refNumber: number } | { kind: 'highlight'; highlight: Highlight };

interface PdfPageProps {
  pdf: pdfjsLib.PDFDocumentProxy;
  pageNumber: number;
  width: number;
  height: number;
  scale: number;
  /** Trails `scale` while panes are being dragged, so canvases are not redrawn on every frame. */
  renderScale: number;
  active: boolean;
  cropMode: boolean;
  flashToken: number;
  highlights: Highlight[];
  glossary: NotationEntry[];
  skims: SkimMark[];
  lastRef: number;
  onTarget: (target: PageClick, rect: DOMRect) => void;
  onTerm: (entry: NotationEntry | null, rect?: DOMRect) => void;
  onCrop: (pageNumber: number, rect: NormalizedRect) => void;
}

const pct = (v: number) => `${v * 100}%`;
const boxStyle = (r: NormalizedRect): React.CSSProperties => ({
  left: pct(r.x),
  top: pct(r.y),
  width: pct(r.width),
  height: pct(r.height),
});

export const PdfPage: React.FC<PdfPageProps> = React.memo(
  ({
    pdf,
    pageNumber,
    width,
    height,
    scale,
    renderScale,
    active,
    cropMode,
    flashToken,
    highlights,
    glossary,
    skims,
    lastRef,
    onTarget,
    onTerm,
    onCrop,
  }) => {
    const pageRef = useRef<HTMLDivElement>(null);
    const canvasHostRef = useRef<HTMLDivElement>(null);
    const textHostRef = useRef<HTMLDivElement>(null);
    const hoveredRef = useRef<PageTarget | null>(null);
    const [model, setModel] = useState<PageText | null>(null);
    const [targets, setTargets] = useState<PageTarget[]>([]);
    const [skimRects, setSkimRects] = useState<Array<{ mark: SkimMark; rects: NormalizedRect[] }>>([]);
    const [located, setLocated] = useState<Record<string, NormalizedRect[]>>({});
    const [drag, setDrag] = useState<{ x0: number; y0: number; x1: number; y1: number } | null>(null);

    // Draw off-screen and swap in when finished: resizing never flashes a blank page.
    useEffect(() => {
      const host = canvasHostRef.current;
      if (!host) return;
      if (!active) {
        host.replaceChildren();
        return;
      }
      let cancelled = false;
      let task: pdfjsLib.RenderTask | null = null;
      void (async () => {
        try {
          const page = await pdf.getPage(pageNumber);
          if (cancelled) return;
          const viewport = page.getViewport({ scale: renderScale * Math.min(window.devicePixelRatio || 1, 2) });
          const canvas = document.createElement('canvas');
          canvas.width = Math.floor(viewport.width);
          canvas.height = Math.floor(viewport.height);
          canvas.className = 'block size-full';
          task = page.render({ canvas, viewport });
          await task.promise;
          if (!cancelled) host.replaceChildren(canvas);
        } catch (err: any) {
          if (!cancelled && err?.name !== 'RenderingCancelledException') console.warn('PDF page failed to render', err);
        }
      })();
      return () => {
        cancelled = true;
        task?.cancel();
      };
    }, [pdf, pageNumber, active, renderScale]);

    // The text layer is laid out once; it follows zoom through the --total-scale-factor variable.
    useEffect(() => {
      const host = textHostRef.current;
      if (!host || !active) return;
      let cancelled = false;
      let layer: pdfjsLib.TextLayer | null = null;
      let release: (() => void) | null = null;
      const container = document.createElement('div');
      container.className = 'textLayer';
      host.append(container);
      void (async () => {
        try {
          const page = await pdf.getPage(pageNumber);
          const source = await page.getTextContent();
          if (cancelled) return;
          layer = new pdfjsLib.TextLayer({
            textContentSource: source,
            container,
            viewport: page.getViewport({ scale: 1 }),
          });
          await layer.render();
          if (cancelled) return;
          release = guardSelection(container);
          setModel(buildPageText(container));
        } catch (err) {
          if (!cancelled) console.warn('PDF text layer failed', err);
        }
      })();
      return () => {
        cancelled = true;
        layer?.cancel();
        release?.();
        container.remove();
        setModel(null);
      };
    }, [pdf, pageNumber, active]);

    useEffect(() => {
      setTargets(model && pageRef.current ? findTargets(model, pageRef.current, glossary, lastRef) : []);
    }, [model, glossary, lastRef]);

    useEffect(() => {
      const page = pageRef.current;
      if (!model || !page || !skims.length) {
        setSkimRects([]);
        return;
      }
      setSkimRects(
        skims
          .map((mark) => ({ mark, rects: locateQuote(model, page, mark.text) }))
          .filter((s) => s.rects.length > 0)
      );
    }, [model, skims]);

    // Highlights saved without geometry are matched by their text instead.
    useEffect(() => {
      const page = pageRef.current;
      if (!model || !page) return;
      const missing = highlights.filter((h) => !h.rects?.length);
      setLocated(Object.fromEntries(missing.map((h) => [h.id, locateQuote(model, page, h.text)])));
    }, [model, highlights]);

    const painted = useMemo(
      () => highlights.map((h) => ({ highlight: h, rects: h.rects?.length ? h.rects : located[h.id] || [] })),
      [highlights, located]
    );
    const chips = skims.filter((s) => s.page === pageNumber);

    const at = (e: React.PointerEvent | React.MouseEvent) => {
      const box = pageRef.current!.getBoundingClientRect();
      return { x: (e.clientX - box.left) / box.width, y: (e.clientY - box.top) / box.height, box };
    };

    const screenRect = (rects: NormalizedRect[], y: number, box: DOMRect) => {
      const r = rects.find((c) => y <= c.y + c.height + 0.003) || rects[0];
      return new DOMRect(box.left + r.x * box.width, box.top + r.y * box.height, r.width * box.width, r.height * box.height);
    };

    const handleClick = (e: React.MouseEvent) => {
      if (cropMode || !document.getSelection()?.isCollapsed) return;
      const { x, y, box } = at(e);
      const ref = targets.find((tg) => tg.kind === 'ref' && hits(tg.rects, x, y));
      if (ref?.kind === 'ref') {
        onTarget({ kind: 'ref', refNumber: ref.refNumber }, screenRect(ref.rects, y, box));
        return;
      }
      const hl = [...painted].reverse().find((p) => hits(p.rects, x, y, 0));
      if (hl) onTarget({ kind: 'highlight', highlight: hl.highlight }, screenRect(hl.rects, y, box));
    };

    const handleMove = (e: React.PointerEvent) => {
      if (e.buttons || cropMode) return;
      const { x, y, box } = at(e);
      const target = targets.find((tg) => hits(tg.rects, x, y)) || null;
      const clickable = target?.kind === 'ref' || painted.some((p) => hits(p.rects, x, y, 0));
      textHostRef.current?.firstElementChild?.classList.toggle('over-target', clickable);
      if (target === hoveredRef.current) return;
      hoveredRef.current = target;
      if (target?.kind === 'term') onTerm(target.entry, screenRect(target.rects, y, box));
      else onTerm(null);
    };

    const finishCrop = () => {
      if (!drag) return;
      const rect = {
        x: Math.max(0, Math.min(drag.x0, drag.x1)),
        y: Math.max(0, Math.min(drag.y0, drag.y1)),
        width: 0,
        height: 0,
      };
      rect.width = Math.min(1, Math.max(drag.x0, drag.x1)) - rect.x;
      rect.height = Math.min(1, Math.max(drag.y0, drag.y1)) - rect.y;
      setDrag(null);
      if (rect.width * width * scale > 12 && rect.height * height * scale > 12) onCrop(pageNumber, rect);
    };

    return (
      <div className="mx-auto" style={{ width: width * scale }}>
        {chips.length > 0 && (
          <div className="mb-1.5 flex flex-wrap gap-x-3 gap-y-1 text-xs text-ink-2">
            {[...new Map(chips.map((c) => [c.label, c])).values()].map((c) => (
              <span key={c.label} className="inline-flex items-center gap-1.5">
                <span aria-hidden className="h-2.5 w-3.5 rounded-[2px] opacity-55" style={{ backgroundColor: c.color }} />
                {c.label}
              </span>
            ))}
          </div>
        )}
        <div
          ref={pageRef}
          data-page={pageNumber}
          onClick={handleClick}
          onPointerMove={handleMove}
          onPointerLeave={() => {
            hoveredRef.current = null;
            onTerm(null);
          }}
          className="relative isolate bg-white"
          style={
            {
              width: width * scale,
              height: height * scale,
              boxShadow: 'var(--shadow-page)',
              '--total-scale-factor': scale,
            } as React.CSSProperties
          }
        >
          <div ref={canvasHostRef} className="absolute inset-0 dark:brightness-[0.94]" />

          <div className="pointer-events-none absolute inset-0 z-1 mix-blend-multiply dark:opacity-90">
            {skimRects.map(({ mark, rects }, i) =>
              rects.map((r, k) => (
                <div key={`s${i}-${k}`} className="absolute opacity-20" style={{ ...boxStyle(r), backgroundColor: mark.color }} />
              ))
            )}
            {painted.map(({ highlight, rects }) =>
              rects.map((r, k) => (
                <div
                  key={`${highlight.id}-${k}`}
                  className="absolute rounded-[1px] opacity-45"
                  style={{ ...boxStyle(r), backgroundColor: highlight.color }}
                />
              ))
            )}
            {targets.map((tg, i) =>
              tg.rects.map((r, k) => (
                <div
                  key={`t${i}-${k}`}
                  className={`absolute border-b ${tg.kind === 'ref' ? 'border-accent-solid/45' : 'border-dotted border-[#5f6572]/70'}`}
                  style={boxStyle(r)}
                />
              ))
            )}
          </div>

          <div ref={textHostRef} className={`absolute inset-0 z-2 ${cropMode ? 'pointer-events-none' : ''}`} />

          {cropMode && (
            <div
              className="absolute inset-0 z-3 cursor-crosshair touch-none select-none"
              onPointerDown={(e) => {
                e.preventDefault();
                e.currentTarget.setPointerCapture(e.pointerId);
                const { x, y } = at(e);
                setDrag({ x0: x, y0: y, x1: x, y1: y });
              }}
              onPointerMove={(e) => {
                if (!drag) return;
                const { x, y } = at(e);
                setDrag({ ...drag, x1: x, y1: y });
              }}
              onPointerUp={finishCrop}
              onPointerCancel={() => setDrag(null)}
            >
              {drag && (
                <div
                  className="absolute border border-accent-solid bg-accent-solid/10"
                  style={boxStyle({
                    x: Math.min(drag.x0, drag.x1),
                    y: Math.min(drag.y0, drag.y1),
                    width: Math.abs(drag.x1 - drag.x0),
                    height: Math.abs(drag.y1 - drag.y0),
                  })}
                />
              )}
            </div>
          )}

          {flashToken > 0 && <div key={flashToken} className="page-flash pointer-events-none absolute inset-0 z-4" />}
        </div>
      </div>
    );
  }
);

PdfPage.displayName = 'PdfPage';
