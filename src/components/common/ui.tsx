import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { AlertCircle, Loader2, Trash2, X } from 'lucide-react';
import clsx from 'clsx';
import { twMerge } from 'tailwind-merge';

const cn = (...parts: Array<string | false | null | undefined>) => twMerge(clsx(parts));

/* ---------- Buttons ---------- */

type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  /** One `primary` per surface; `outline` for the action beside it; `quiet` and `link` for the rest. */
  variant?: 'primary' | 'outline' | 'quiet' | 'danger' | 'link';
  size?: 'sm' | 'md';
  icon?: React.ReactNode;
  busy?: boolean;
};

export const Button: React.FC<ButtonProps> = ({
  variant = 'quiet',
  size = 'md',
  icon,
  busy,
  className,
  children,
  disabled,
  title,
  ...rest
}) => (
  <button
    type="button"
    data-tip={title}
    disabled={disabled || busy}
    aria-busy={busy || undefined}
    className={cn(
      'press inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap font-medium transition-[background-color,border-color,color,filter,transform] disabled:opacity-45',
      size === 'sm' ? 'text-xs' : 'text-[13px]',
      variant !== 'link' && (size === 'sm' ? 'h-7 rounded-md px-2' : 'h-8 rounded-md px-3'),
      variant === 'primary' && 'bg-accent-solid text-white shadow-raised hover:enabled:brightness-110',
      variant === 'outline' &&
        'border border-line-strong bg-elevated text-ink hover:enabled:border-line-control hover:enabled:bg-hover',
      variant === 'quiet' && 'px-2.5 text-ink-2 hover:enabled:bg-hover hover:enabled:text-ink',
      variant === 'danger' && 'px-2.5 text-bad hover:enabled:bg-bad/10',
      variant === 'link' && 'rounded-sm text-accent underline-offset-3 hover:enabled:underline',
      className
    )}
    {...rest}
  >
    {busy ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : icon}
    {children}
  </button>
);

type IconButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  label: string;
  shortcut?: string;
  active?: boolean;
};

export const IconButton: React.FC<IconButtonProps> = ({ label, shortcut, active, className, children, ...rest }) => (
  <button
    type="button"
    aria-label={label}
    aria-pressed={active}
    aria-keyshortcuts={shortcut?.replace('Ctrl', 'Control')}
    data-tip={label}
    data-tip-keys={shortcut}
    className={cn(
      'press inline-flex size-7 shrink-0 items-center justify-center rounded-md text-ink-3 transition-[background-color,color,transform] hover:enabled:bg-hover hover:enabled:text-ink disabled:opacity-35 aria-expanded:bg-active aria-expanded:text-ink',
      active && 'bg-accent-soft text-accent hover:enabled:bg-accent-soft hover:enabled:text-accent',
      className
    )}
    {...rest}
  >
    {children}
  </button>
);

export const Kbd: React.FC<{ children: React.ReactNode; className?: string }> = ({ children, className }) => (
  <kbd
    className={cn(
      'inline-flex h-[18px] min-w-[18px] items-center justify-center rounded border border-line-strong bg-elevated px-1 text-[11px] font-medium leading-none text-ink-2',
      className
    )}
  >
    {children}
  </kbd>
);

/** Deleting asks once, in place, then falls back to the resting icon. */
export const ConfirmDelete: React.FC<{
  label: string;
  confirmLabel: string;
  onConfirm: () => void;
  icon?: React.ReactNode;
  className?: string;
}> = ({ label, confirmLabel, onConfirm, icon, className }) => {
  const [armed, setArmed] = useState(false);

  useEffect(() => {
    if (!armed) return;
    const timer = setTimeout(() => setArmed(false), 4000);
    return () => clearTimeout(timer);
  }, [armed]);

  if (armed) {
    return (
      <button
        type="button"
        autoFocus
        aria-label={`${label}: ${confirmLabel}`}
        onBlur={() => setArmed(false)}
        onClick={(e) => {
          e.stopPropagation();
          setArmed(false);
          onConfirm();
        }}
        className="press h-6 shrink-0 whitespace-nowrap rounded-md bg-bad px-2 text-xs font-medium text-canvas"
      >
        {confirmLabel}
      </button>
    );
  }
  return (
    <IconButton
      label={label}
      className={cn('hover:enabled:text-bad', className)}
      onClick={(e) => {
        e.stopPropagation();
        setArmed(true);
      }}
    >
      {icon || <Trash2 className="size-3.5" />}
    </IconButton>
  );
};

/* ---------- Segmented control ---------- */

interface SegmentedProps<T extends string> {
  value: T;
  options: Array<{ id: T; label: string; icon?: React.ReactNode; title?: string; count?: number }>;
  onChange: (id: T) => void;
  label: string;
  className?: string;
  /** Drop the text and keep the icons while the parent container is narrow. */
  compact?: boolean;
}

export function Segmented<T extends string>({ value, options, onChange, label, className, compact }: SegmentedProps<T>) {
  return (
    <div role="group" aria-label={label} className={cn('inline-flex shrink-0 rounded-lg bg-active p-0.5', className)}>
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          aria-pressed={value === o.id}
          aria-label={compact ? o.label : undefined}
          data-tip={o.title && o.title !== o.label ? o.title : undefined}
          onClick={() => onChange(o.id)}
          className={cn(
            'inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-md px-2.5 text-xs font-medium transition-[background-color,color,box-shadow]',
            value === o.id ? 'bg-elevated text-ink shadow-raised dark:bg-white/14' : 'text-ink-2 hover:text-ink'
          )}
        >
          {o.icon}
          <span className={compact && o.icon ? 'hidden @2xl:inline' : undefined}>{o.label}</span>
          {o.count !== undefined && <span className="tabular-nums text-ink-2">{o.count}</span>}
        </button>
      ))}
    </div>
  );
}

/* ---------- Form controls ---------- */

export const Switch: React.FC<{ checked: boolean; onChange: (v: boolean) => void; label: string; disabled?: boolean }> = ({
  checked,
  onChange,
  label,
  disabled,
}) => (
  <button
    type="button"
    role="switch"
    aria-checked={checked}
    aria-label={label}
    disabled={disabled}
    onClick={() => onChange(!checked)}
    // The track is 18px tall; the pseudo-element brings the target to 26px.
    className={cn(
      'relative h-[18px] w-8 shrink-0 rounded-full transition-colors before:absolute before:-inset-1 disabled:opacity-45',
      checked ? 'bg-accent-solid' : 'bg-line-control'
    )}
  >
    <span
      className={cn(
        'absolute left-0.5 top-0.5 size-3.5 rounded-full bg-white shadow-raised transition-transform',
        checked && 'translate-x-3.5'
      )}
    />
  </button>
);

/** Label above its control, help or error below. The label also names the control. */
export const Field: React.FC<{
  label: string;
  hint?: React.ReactNode;
  error?: string;
  className?: string;
  children: (props: { id: string; 'aria-describedby'?: string; 'aria-invalid'?: true }) => React.ReactNode;
}> = ({ label, hint, error, className, children }) => {
  const id = useId();
  const note = error || hint;
  return (
    <div className={cn('min-w-0', className)}>
      <label htmlFor={id} className="mb-1.5 block text-xs font-medium text-ink-2">
        {label}
      </label>
      {children({
        id,
        'aria-describedby': note ? `${id}-note` : undefined,
        'aria-invalid': error ? true : undefined,
      })}
      {note && (
        <p id={`${id}-note`} className={cn('mt-1.5 text-xs leading-relaxed', error ? 'text-bad' : 'text-ink-3')}>
          {note}
        </p>
      )}
    </div>
  );
};

/* ---------- Popover ---------- */

const FOCUSABLE =
  'button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex="0"]';

interface PopoverProps {
  trigger: (props: { open: boolean; toggle: () => void }) => React.ReactNode;
  children: (close: () => void) => React.ReactNode;
  align?: 'left' | 'right';
  side?: 'bottom' | 'top';
  className?: string;
}

/** Arrow keys move through the items, Escape closes, and focus goes back to the trigger. */
export const Popover: React.FC<PopoverProps> = ({ trigger, children, align = 'left', side = 'bottom', className }) => {
  const [open, setOpen] = useState(false);
  const [placement, setPlacement] = useState(side);
  const rootRef = useRef<HTMLDivElement>(null);
  const panelRef = useRef<HTMLDivElement>(null);

  const close = useCallback((restoreFocus: boolean) => {
    setOpen(false);
    if (restoreFocus) rootRef.current?.querySelector<HTMLElement>(FOCUSABLE)?.focus();
  }, []);

  useLayoutEffect(() => {
    if (!open || !panelRef.current || !rootRef.current) return;
    const height = panelRef.current.offsetHeight + 12;
    const anchor = rootRef.current.getBoundingClientRect();
    const below = window.innerHeight - anchor.bottom;
    const above = anchor.top;
    if (side === 'bottom') setPlacement(below < height && above > below ? 'top' : 'bottom');
    else setPlacement(above < height && below > above ? 'bottom' : 'top');
  }, [open, side]);

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: PointerEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) close(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        close(true);
        return;
      }
      if (e.key === 'Tab') {
        // Leaving the panel with Tab closes it once the browser has moved the focus.
        setTimeout(() => {
          if (!rootRef.current?.contains(document.activeElement)) setOpen(false);
        });
        return;
      }
      if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
      const active = document.activeElement;
      if (active instanceof HTMLTextAreaElement || active instanceof HTMLSelectElement) return;
      const items = [...(panelRef.current?.querySelectorAll<HTMLElement>(FOCUSABLE) || [])];
      if (!items.length || !rootRef.current?.contains(active)) return;
      e.preventDefault();
      const at = items.indexOf(active as HTMLElement);
      const step = e.key === 'ArrowDown' ? 1 : -1;
      items[at < 0 ? (step > 0 ? 0 : items.length - 1) : (at + step + items.length) % items.length].focus();
    };
    document.addEventListener('pointerdown', onPointer, true);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onPointer, true);
      document.removeEventListener('keydown', onKey);
    };
  }, [open, close]);

  return (
    <div ref={rootRef} className="relative inline-flex">
      {trigger({ open, toggle: () => setOpen((v) => !v) })}
      {open && (
        <div
          ref={panelRef}
          data-popover
          className={cn(
            'fade-up absolute z-popover min-w-44 rounded-lg bg-elevated p-1 shadow-float',
            align === 'left' ? 'left-0' : 'right-0',
            placement === 'bottom' ? 'top-full mt-1.5' : 'bottom-full mb-1.5',
            className
          )}
        >
          {children(() => close(true))}
        </div>
      )}
    </div>
  );
};

export const MenuItem: React.FC<
  React.ButtonHTMLAttributes<HTMLButtonElement> & { icon?: React.ReactNode; hint?: string; selected?: boolean }
> = ({ icon, hint, selected, className, children, ...rest }) => (
  <button
    type="button"
    aria-current={selected || undefined}
    className={cn(
      'flex min-h-8 w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left text-[13px] text-ink hover:enabled:bg-hover focus-visible:bg-hover disabled:opacity-45',
      selected && 'bg-active',
      className
    )}
    {...rest}
  >
    {icon && <span className="inline-flex size-4 shrink-0 items-center justify-center text-ink-3">{icon}</span>}
    <span className="min-w-0 flex-1 truncate">{children}</span>
    {hint && <span className="shrink-0 text-xs text-ink-3">{hint}</span>}
  </button>
);

/* ---------- Modal ---------- */

export const Modal: React.FC<{
  title: React.ReactNode;
  subtitle?: React.ReactNode;
  actions?: React.ReactNode;
  footer?: React.ReactNode;
  closeLabel: string;
  onClose: () => void;
  className?: string;
  children: React.ReactNode;
}> = ({ title, subtitle, actions, footer, closeLabel, onClose, className, children }) => {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    // A field inside may already have taken the focus.
    if (!panelRef.current?.contains(document.activeElement)) panelRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        // An open menu closes first; the dialog stays.
        if (panelRef.current?.querySelector('[data-popover]')) return;
        closeRef.current();
        return;
      }
      if (e.key !== 'Tab' || !panelRef.current) return;
      const items = panelRef.current.querySelectorAll<HTMLElement>(FOCUSABLE);
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      if (e.shiftKey && (document.activeElement === first || document.activeElement === panelRef.current)) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && document.activeElement === last) {
        e.preventDefault();
        first.focus();
      }
    };
    // Capture: the open menu is still in the document when the dialog decides whether Escape is its own.
    document.addEventListener('keydown', onKey, true);
    return () => {
      document.removeEventListener('keydown', onKey, true);
      previous?.focus?.();
    };
  }, []);

  return (
    <div
      className="fade-in fixed inset-0 z-modal flex items-center justify-center bg-scrim p-4 backdrop-blur-[2px]"
      onPointerDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        className={cn(
          'fade-up flex max-h-[88dvh] w-full max-w-xl flex-col overflow-hidden rounded-xl bg-elevated shadow-float outline-none',
          className
        )}
      >
        <div className="flex items-start justify-between gap-4 px-5 pb-3 pt-4">
          <div className="min-w-0">
            <h2 id={titleId} className="text-base font-semibold leading-snug tracking-[-0.01em]">
              {title}
            </h2>
            {subtitle && <p className="mt-0.5 truncate text-[13px] text-ink-2">{subtitle}</p>}
          </div>
          <div className="flex shrink-0 items-center gap-1">
            {actions}
            <IconButton label={closeLabel} onClick={onClose}>
              <X className="size-4" />
            </IconButton>
          </div>
        </div>
        <div className="flex min-h-0 flex-1 flex-col">{children}</div>
        {footer && <div className="flex items-center justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>}
      </div>
    </div>
  );
};

/* ---------- Page structure ---------- */

/** Title, one line of context and the actions of a top-level view. Library, Discover and Agents share it. */
export const PageHeader: React.FC<{ title: string; children?: React.ReactNode; actions?: React.ReactNode }> = ({
  title,
  children,
  actions,
}) => (
  <header className="flex flex-wrap items-start justify-between gap-x-6 gap-y-3">
    <div className="min-w-0 flex-[1_1_18rem]">
      <h1 className="line-clamp-2 text-2xl font-semibold leading-tight tracking-[-0.022em]">{title}</h1>
      {children && <div className="mt-1.5 max-w-[68ch] text-pretty text-sm leading-relaxed text-ink-2">{children}</div>}
    </div>
    {actions && <div className="flex shrink-0 items-center gap-2">{actions}</div>}
  </header>
);

/** What this place is for, and the way to fill it. Left-aligned, where the content will be. */
export const EmptyState: React.FC<{
  title: string;
  children?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}> = ({ title, children, actions, className }) => (
  <div className={cn('fade-in py-10', className)}>
    <h2 className="text-[15px] font-semibold">{title}</h2>
    {children && <div className="mt-1 max-w-[60ch] text-sm leading-relaxed text-ink-2">{children}</div>}
    {actions && <div className="mt-4 flex flex-wrap items-center gap-2">{actions}</div>}
  </div>
);

/** A failure where the content should be, with the way to try again. */
export const ErrorNotice: React.FC<{ title: string; message?: string; action?: React.ReactNode; className?: string }> = ({
  title,
  message,
  action,
  className,
}) => (
  <div role="alert" className={cn('fade-in flex items-start gap-3 rounded-lg bg-bad/8 px-4 py-3.5', className)}>
    <AlertCircle className="mt-0.5 size-4 shrink-0 text-bad" aria-hidden />
    <div className="min-w-0 flex-1">
      <p className="text-sm font-medium">{title}</p>
      {message && message !== title && <p className="mt-0.5 break-words text-[13px] leading-relaxed text-ink-2">{message}</p>}
    </div>
    {action}
  </div>
);

/* ---------- Small pieces ---------- */

export const Spinner: React.FC<{ className?: string }> = ({ className }) => (
  <Loader2 aria-hidden className={cn('size-4 animate-spin text-ink-3', className)} />
);

const LINE_WIDTHS = ['96%', '88%', '93%', '61%', '90%', '78%'];

export const SkeletonLines: React.FC<{ lines?: number; className?: string }> = ({ lines = 3, className }) => (
  <div className={cn('space-y-3', className)} aria-hidden>
    {Array.from({ length: lines }, (_, i) => (
      <div key={i} className="skeleton h-3" style={{ width: LINE_WIDTHS[i % LINE_WIDTHS.length] }} />
    ))}
  </div>
);

/** Rows shaped like a paper: title, authors, two lines of summary. */
export const SkeletonPapers: React.FC<{ rows?: number; className?: string }> = ({ rows = 3, className }) => (
  <div className={cn('divide-y divide-line', className)} aria-hidden>
    {Array.from({ length: rows }, (_, i) => (
      <div key={i} className="py-5" style={{ opacity: 1 - i * 0.22 }}>
        <div className="skeleton h-4" style={{ width: ['58%', '71%', '46%', '63%'][i % 4] }} />
        <div className="skeleton mt-3 h-3" style={{ width: ['34%', '41%', '29%', '37%'][i % 4] }} />
        <div className="skeleton mt-4 h-3 max-w-[78ch]" />
        <div className="skeleton mt-2 h-3 max-w-[60ch]" />
      </div>
    ))}
  </div>
);

/** Stands in for a view while its code loads. */
export const ViewSkeleton: React.FC<{ title: string }> = ({ title }) => (
  <main aria-busy className="min-h-0 flex-1 overflow-hidden">
    <h1 className="sr-only">{title}</h1>
    <div className="mx-auto max-w-5xl px-5 pt-9 sm:px-8 lg:px-12" aria-hidden>
      <div className="skeleton h-6 w-44" />
      <div className="skeleton mt-3 h-3 w-80 max-w-full" />
      <div className="skeleton mt-7 h-11 w-full rounded-lg" />
      <SkeletonPapers className="mt-4" />
    </div>
  </main>
);

/** `[Page 4 · Sec. 3.2]` citation that jumps the PDF. */
export const PageChip: React.FC<{ onClick: () => void; title?: string; children: React.ReactNode }> = ({
  onClick,
  title,
  children,
}) => (
  <button
    type="button"
    onClick={onClick}
    data-tip={title || undefined}
    className="mx-0.5 inline-block max-w-full truncate rounded bg-accent-soft px-1.5 align-baseline font-sans text-[11px] font-medium leading-[1.65] text-accent transition-colors hover:bg-accent-solid hover:text-white"
  >
    {children}
  </button>
);

const KEY_STEP = 24;

export const ResizeHandle: React.FC<{
  onDrag: (dx: number) => void;
  onEnd?: () => void;
  label: string;
  /** Position of the divider as a percentage of its range, read out by screen readers. */
  value: number;
}> = ({ onDrag, onEnd, label, value }) => {
  const lastX = useRef(0);
  return (
    <div
      role="separator"
      tabIndex={0}
      aria-orientation="vertical"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-valuenow={Math.round(value)}
      className="group relative z-10 w-px shrink-0 cursor-col-resize touch-none bg-line outline-none"
      onKeyDown={(e) => {
        if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
        e.preventDefault();
        onDrag(e.key === 'ArrowLeft' ? -KEY_STEP : KEY_STEP);
        onEnd?.();
      }}
      onPointerDown={(e) => {
        e.preventDefault();
        lastX.current = e.clientX;
        e.currentTarget.setPointerCapture(e.pointerId);
      }}
      onPointerMove={(e) => {
        if (!e.currentTarget.hasPointerCapture(e.pointerId)) return;
        onDrag(e.clientX - lastX.current);
        lastX.current = e.clientX;
      }}
      onPointerUp={() => onEnd?.()}
    >
      <div className="absolute inset-y-0 -left-1.5 w-3 after:absolute after:inset-y-0 after:left-[5px] after:w-0.5 after:transition-colors group-hover:after:bg-accent/60 group-focus-visible:after:bg-accent group-active:after:bg-accent" />
    </div>
  );
};
