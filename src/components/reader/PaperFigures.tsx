import React, { useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { useTranslation } from 'react-i18next';
import { ChevronRight, X } from 'lucide-react';
import { api } from '../../services/api';
import type { PaperFigure } from '../../types/folia';
import { MarkdownRenderer } from '../common/MarkdownRenderer';
import { IconButton, PageChip } from '../common/ui';

interface FigureProps {
  figure: PaperFigure;
  /** Bumped when the PDF is replaced, so an old image is not served from cache. */
  version: number;
  onJumpToPage: (page: number) => void;
}

/** Captions usually repeat the label we already print in bold. */
const captionText = (caption: string) => caption.replace(/^\s*fig(?:ure|ura)?\.?\s*\d+\w?\s*[:.\-–—]\s*/i, '').trim();

const useFigureLabel = (figure: PaperFigure) => {
  const { t } = useTranslation();
  return figure.label || t('visual.figureN', { number: figure.figure_number });
};

/** Portalled to the body: containers in the reading column would otherwise trap a fixed overlay. */
const Lightbox: React.FC<{ figure: PaperFigure; src: string; onClose: () => void }> = ({ figure, src, onClose }) => {
  const { t } = useTranslation();
  const label = useFigureLabel(figure);
  const panelRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    panelRef.current?.querySelector('button')?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        closeRef.current();
      } else if (e.key === 'Tab') e.preventDefault(); // Close is the only control.
    };
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      previous?.focus?.();
    };
  }, []);

  const ratio = figure.width && figure.height ? figure.width / figure.height : 0;
  return createPortal(
    <div
      ref={panelRef}
      role="dialog"
      aria-modal="true"
      aria-label={label}
      onClick={onClose}
      className="fade-in fixed inset-0 z-modal flex cursor-zoom-out flex-col items-center justify-center gap-4 bg-[#080a0f]/85 p-6 font-sans"
    >
      <IconButton
        label={t('visual.closeZoom')}
        onClick={onClose}
        className="absolute right-4 top-4 text-white/80 hover:enabled:bg-white/15 hover:enabled:text-white"
      >
        <X className="size-4" />
      </IconButton>
      <div className="min-h-0 cursor-default rounded-lg bg-white p-4" onClick={(e) => e.stopPropagation()}>
        <img
          src={src}
          alt={captionText(figure.caption) || label}
          className="block h-auto max-h-[78dvh] max-w-full object-contain"
          style={ratio ? { width: `min(90vw, ${(78 * ratio).toFixed(2)}dvh)` } : undefined}
        />
      </div>
      <p
        className="line-clamp-3 max-w-[80ch] cursor-default text-center text-[13px] leading-relaxed text-white/80"
        onClick={(e) => e.stopPropagation()}
      >
        <span className="font-semibold text-white">{label}</span> {captionText(figure.caption)}
      </p>
    </div>,
    document.body
  );
};

/** A figure from the PDF. It keeps a white mat in both themes, because its ink is black. */
export const PaperFigureView: React.FC<FigureProps> = ({ figure, version, onJumpToPage }) => {
  const { t } = useTranslation();
  const [zoomed, setZoomed] = useState(false);
  const [missing, setMissing] = useState(false);
  const label = useFigureLabel(figure);
  const caption = captionText(figure.caption);
  const src = api.assetUrl(figure.image_url, version);

  return (
    <figure className="my-9 font-sans">
      {!missing && (
        <button
          type="button"
          aria-label={t('visual.zoomFigure', { label })}
          data-tip={t('visual.zoomFigure', { label })}
          onClick={() => setZoomed(true)}
          className="block w-full !cursor-zoom-in rounded-lg border border-line bg-white p-3 transition-[border-color,box-shadow] hover:border-line-control hover:shadow-raised"
        >
          <img
            src={src}
            alt={caption || label}
            loading="lazy"
            onError={() => setMissing(true)}
            className="block h-auto max-h-[560px] w-full object-contain"
            style={figure.width && figure.height ? { aspectRatio: `${figure.width} / ${figure.height}` } : undefined}
          />
        </button>
      )}
      <figcaption className="mt-3 text-[13px] leading-[1.6]">
        <div className="flex items-baseline gap-2">
          <span className="font-semibold text-ink">{label}</span>
          <PageChip title={t('reader.jumpToPdf')} onClick={() => onJumpToPage(figure.page_number)}>
            {t('reader.pageN', { page: figure.page_number })}
          </PageChip>
        </div>
        {figure.explanation && (
          <div className="mt-1.5">
            <span className="text-xs font-medium text-accent">{t('visual.whatToLookFor')}</span>
            <MarkdownRenderer content={figure.explanation} className="chat-prose !text-[13.5px] !leading-[1.6]" onCitationClick={onJumpToPage} />
          </div>
        )}
        {caption && <p className="mt-1.5 text-xs leading-relaxed text-ink-3">{caption}</p>}
      </figcaption>
      {zoomed && <Lightbox figure={figure} src={src} onClose={() => setZoomed(false)} />}
    </figure>
  );
};

/** Figures from parts of the paper the Living Paper does not show, such as an appendix. */
export const ExtraFigures: React.FC<Omit<FigureProps, 'figure'> & { figures: PaperFigure[] }> = ({ figures, ...rest }) => {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  if (!figures.length) return null;
  return (
    <section className="mt-14 border-t border-line pt-3 font-sans">
      <button
        type="button"
        aria-expanded={open}
        onClick={() => setOpen((v) => !v)}
        className="flex w-full items-center gap-2.5 py-2 text-left text-sm font-semibold hover:text-accent"
      >
        <ChevronRight className={`size-3.5 text-ink-3 transition-transform ${open ? 'rotate-90' : ''}`} />
        {t('visual.paperFigures')}
        <span className="font-normal tabular-nums text-ink-3">{figures.length}</span>
      </button>
      {open && figures.map((f) => <PaperFigureView key={f.id} figure={f} {...rest} />)}
    </section>
  );
};
