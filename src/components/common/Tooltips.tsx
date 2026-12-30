import React, { useEffect, useLayoutEffect, useRef, useState } from 'react';
import { Kbd } from './ui';

const DELAY_MS = 450;
const GAP = 7;

interface Tip {
  text: string;
  keys: string;
  anchor: DOMRect;
}

/**
 * One tooltip for the window. Any element with `data-tip` gets it, on hover and on keyboard focus.
 * The text repeats the accessible name, so it stays out of the accessibility tree.
 */
export const Tooltips: React.FC = () => {
  const [tip, setTip] = useState<Tip | null>(null);
  const boxRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let timer = 0;
    let current: Element | null = null;
    const hide = () => {
      window.clearTimeout(timer);
      current = null;
      setTip(null);
    };
    const show = (el: Element, delay: number) => {
      if (el === current) return;
      hide();
      current = el;
      timer = window.setTimeout(() => {
        const text = el.getAttribute('data-tip');
        if (!text || !el.isConnected) return;
        setTip({ text, keys: el.getAttribute('data-tip-keys') || '', anchor: el.getBoundingClientRect() });
      }, delay);
    };
    const target = (e: Event) => (e.target instanceof Element ? e.target.closest('[data-tip]') : null);
    const onOver = (e: PointerEvent) => {
      if (e.pointerType === 'touch') return;
      const el = target(e);
      if (el) show(el, DELAY_MS);
      else if (current) hide();
    };
    const onFocus = (e: FocusEvent) => {
      const el = target(e);
      if (el?.matches(':focus-visible')) show(el, 0);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') hide();
    };
    document.addEventListener('pointerover', onOver);
    document.addEventListener('pointerdown', hide);
    document.addEventListener('focusin', onFocus);
    document.addEventListener('focusout', hide);
    document.addEventListener('keydown', onKey);
    document.addEventListener('wheel', hide, { passive: true });
    window.addEventListener('blur', hide);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('pointerover', onOver);
      document.removeEventListener('pointerdown', hide);
      document.removeEventListener('focusin', onFocus);
      document.removeEventListener('focusout', hide);
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('wheel', hide);
      window.removeEventListener('blur', hide);
    };
  }, []);

  // Measured before paint, so the box never shows outside the window.
  useLayoutEffect(() => {
    const box = boxRef.current;
    if (!box || !tip) return;
    const { anchor } = tip;
    const left = anchor.left + anchor.width / 2 - box.offsetWidth / 2;
    const below = anchor.bottom + GAP;
    const fits = below + box.offsetHeight < window.innerHeight - 4;
    box.style.left = `${Math.max(6, Math.min(left, window.innerWidth - box.offsetWidth - 6))}px`;
    box.style.top = `${fits ? below : anchor.top - GAP - box.offsetHeight}px`;
  }, [tip]);

  if (!tip) return null;
  return (
    <div
      ref={boxRef}
      aria-hidden
      className="fade-in pointer-events-none fixed z-tooltip flex max-w-72 items-center gap-2 rounded-md bg-elevated px-2 py-1 text-xs leading-snug text-ink shadow-float"
    >
      {tip.text}
      {tip.keys && <Kbd className="bg-transparent">{tip.keys}</Kbd>}
    </div>
  );
};
