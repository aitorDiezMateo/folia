import React, { useEffect, useRef, useState } from 'react';
import { Loader2, Trash2, X } from 'lucide-react';
import clsx from 'clsx';
import { twMerge } from 'tailwind-merge';

const cn = (...parts: Array<string | false | null | undefined>) => twMerge(clsx(parts));

/* ---------- Buttons ---------- */

type ButtonProps = React.ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: 'primary' | 'quiet' | 'link';
  icon?: React.ReactNode;
  busy?: boolean;
};

export const Button: React.FC<ButtonProps> = ({
  variant = 'quiet',
  icon,
  busy,
  className,
  children,
  disabled,
  ...rest
}) => (
  <button
    type="button"
    disabled={disabled || busy}
    className={cn(
      'inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap text-[13px] font-medium transition-colors disabled:opacity-45',
      variant === 'primary' && 'h-8 rounded-md bg-accent-solid px-3 text-white hover:enabled:brightness-110',
      variant === 'quiet' && 'h-8 rounded-md px-2.5 text-ink-2 hover:enabled:bg-hover hover:enabled:text-ink',
      variant === 'link' && 'text-accent hover:enabled:underline underline-offset-3',
      className
    )}
    {...rest}
  >
    {busy ? <Loader2 className="size-3.5 animate-spin" /> : icon}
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
    title={shortcut ? `${label} (${shortcut})` : label}
    className={cn(
      'inline-flex size-7 shrink-0 items-center justify-center rounded-md text-ink-3 transition-colors hover:enabled:bg-hover hover:enabled:text-ink disabled:opacity-35',
      active && 'text-accent hover:enabled:text-accent',
      className
    )}
    {...rest}
  >
    {children}
  </button>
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
    const timer = setTimeout(() => setArmed(false), 3000);
    return () => clearTimeout(timer);
  }, [armed]);

  if (armed) {
    return (
      <button
        type="button"
        autoFocus
        onBlur={() => setArmed(false)}
        onClick={(e) => {
          e.stopPropagation();
          setArmed(false);
          onConfirm();
        }}
        className="h-6 shrink-0 whitespace-nowrap rounded-md bg-bad/10 px-2 text-xs font-medium text-bad"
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
  options: Array<{ id: T; label: string; icon?: React.ReactNode; title?: string }>;
  onChange: (id: T) => void;
  label: string;
  className?: string;
  /** Drop the text and keep the icons while the parent container is narrow. */
  compact?: boolean;
}

export function Segmented<T extends string>({ value, options, onChange, label, className, compact }: SegmentedProps<T>) {
  return (
    <div role="group" aria-label={label} className={cn('inline-flex shrink-0 rounded-md bg-hover p-0.5', className)}>
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          aria-pressed={value === o.id}
          title={o.title || o.label}
          onClick={() => onChange(o.id)}
          className={cn(
            'inline-flex h-6 items-center gap-1.5 whitespace-nowrap rounded-[5px] px-2.5 text-xs font-medium transition-colors',
            value === o.id
              ? 'bg-elevated text-ink shadow-[0_1px_2px_rgba(0,0,0,0.1)] dark:bg-white/12'
              : 'text-ink-2 hover:text-ink'
          )}
        >
          {o.icon}
          <span className={compact && o.icon ? 'hidden @2xl:inline' : undefined}>{o.label}</span>
        </button>
      ))}
    </div>
  );
}

/* ---------- Popover ---------- */

interface PopoverProps {
  trigger: (props: { open: boolean; toggle: () => void }) => React.ReactNode;
  children: (close: () => void) => React.ReactNode;
  align?: 'left' | 'right';
  side?: 'bottom' | 'top';
  className?: string;
}

export const Popover: React.FC<PopoverProps> = ({ trigger, children, align = 'left', side = 'bottom', className }) => {
  const [open, setOpen] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const onPointer = (e: PointerEvent) => {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') setOpen(false);
    };
    document.addEventListener('pointerdown', onPointer, true);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('pointerdown', onPointer, true);
      document.removeEventListener('keydown', onKey);
    };
  }, [open]);

  return (
    <div ref={rootRef} className="relative inline-flex">
      {trigger({ open, toggle: () => setOpen((v) => !v) })}
      {open && (
        <div
          data-popover
          className={cn(
            'fade-up absolute z-40 min-w-44 rounded-lg border border-line bg-elevated p-1 shadow-float',
            align === 'left' ? 'left-0' : 'right-0',
            side === 'bottom' ? 'top-full mt-1.5' : 'bottom-full mb-1.5',
            className
          )}
        >
          {children(() => setOpen(false))}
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
    className={cn(
      'flex w-full items-center gap-2.5 rounded-md px-2 py-1.5 text-left text-[13px] text-ink hover:enabled:bg-hover disabled:opacity-45',
      selected && 'bg-hover',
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
  const panelRef = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  useEffect(() => {
    closeRef.current = onClose;
  }, [onClose]);

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    panelRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        // An open menu closes first; the dialog stays.
        if (panelRef.current?.querySelector('[data-popover]')) return;
        closeRef.current();
        return;
      }
      if (e.key !== 'Tab' || !panelRef.current) return;
      const items = panelRef.current.querySelectorAll<HTMLElement>(
        'button:not(:disabled), input, select, textarea, a[href]'
      );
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
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('keydown', onKey);
      previous?.focus?.();
    };
  }, []);

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/35 p-4 backdrop-blur-[3px] dark:bg-black/60"
      onPointerDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        ref={panelRef}
        role="dialog"
        aria-modal="true"
        tabIndex={-1}
        className={cn(
          'fade-up flex max-h-[86vh] w-full max-w-xl flex-col overflow-hidden rounded-xl bg-elevated shadow-float outline-none',
          className
        )}
      >
        <div className="flex items-start justify-between gap-4 px-5 pb-3 pt-4">
          <div className="min-w-0">
            <h2 className="text-[15px] font-semibold leading-snug">{title}</h2>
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
        {footer && <div className="flex justify-end gap-2 border-t border-line px-5 py-3">{footer}</div>}
      </div>
    </div>
  );
};

/* ---------- Small pieces ---------- */

export const Spinner: React.FC<{ className?: string }> = ({ className }) => (
  <Loader2 className={cn('size-4 animate-spin text-ink-3', className)} />
);

const LINE_WIDTHS = ['96%', '88%', '93%', '61%', '90%', '78%'];

export const SkeletonLines: React.FC<{ lines?: number; className?: string }> = ({ lines = 3, className }) => (
  <div className={cn('space-y-3', className)} aria-hidden>
    {Array.from({ length: lines }, (_, i) => (
      <div key={i} className="skeleton h-3" style={{ width: LINE_WIDTHS[i % LINE_WIDTHS.length] }} />
    ))}
  </div>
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
    title={title}
    className="mx-0.5 inline-block max-w-full truncate rounded bg-accent-soft px-1.5 align-baseline font-sans text-[11px] font-medium leading-[1.65] text-accent transition-colors hover:bg-accent-solid hover:text-white"
  >
    {children}
  </button>
);

export const ResizeHandle: React.FC<{ onDrag: (dx: number) => void; onEnd?: () => void; label: string }> = ({
  onDrag,
  onEnd,
  label,
}) => {
  const lastX = useRef(0);
  return (
    <div
      role="separator"
      aria-orientation="vertical"
      aria-label={label}
      className="group relative z-10 w-px shrink-0 cursor-col-resize touch-none bg-line"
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
      <div className="absolute inset-y-0 -left-1.5 w-3 transition-colors after:absolute after:inset-y-0 after:left-[5px] after:w-0.5 after:transition-colors group-hover:after:bg-accent/60" />
    </div>
  );
};
