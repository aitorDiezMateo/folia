/** Folia runs as a Tauri app or in a browser tab against `npm run backend`. */
export const isDesktopApp = '__TAURI_INTERNALS__' in window;

/** Smooth scrolling is travel, so it follows the system's motion setting. */
export const scrollMotion = (): ScrollBehavior =>
  window.matchMedia('(prefers-reduced-motion: reduce)').matches ? 'auto' : 'smooth';

/** Lower case and without accents, so "analisis" finds "Análisis". */
export const searchable = (text: string): string =>
  text
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase();

const isVisible = (el: HTMLElement) => el.offsetParent !== null;

/** Views stay mounted while hidden, so the one on screen is found by its layout. */
export const focusVisible = (selector: string): boolean => {
  const target = [...document.querySelectorAll<HTMLElement>(selector)].find(isVisible);
  target?.focus();
  return Boolean(target);
};
