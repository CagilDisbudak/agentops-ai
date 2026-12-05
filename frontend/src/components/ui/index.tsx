// Small, dependency-free UI primitives in the shadcn/ui style (Tailwind classes composed with `cn`).

import { AlertTriangle, Check, ChevronDown, CircleHelp, Inbox, Loader2, X } from "lucide-react";
import {
  type ButtonHTMLAttributes,
  forwardRef,
  type HTMLAttributes,
  type InputHTMLAttributes,
  type ReactNode,
  type SelectHTMLAttributes,
  type TextareaHTMLAttributes,
  useEffect,
  useId,
  useRef,
  useState,
} from "react";

import { ApiError } from "@/api/client";
import { useT } from "@/i18n";
import { cn } from "@/lib/cn";

// -- buttons ----------------------------------------------------------------------------------------
type Variant = "primary" | "secondary" | "ghost" | "danger" | "success";
const variants: Record<Variant, string> = {
  primary: "bg-brand text-white shadow-[0_6px_20px_-8px_rgba(79,70,229,0.6)] hover:brightness-110 disabled:hover:brightness-100",
  secondary: "bg-surface-1 text-fg hover:bg-surface-2 border border-border shadow-sm",
  ghost: "text-muted hover:text-fg hover:bg-surface-2",
  danger: "bg-surface-1 text-bad border border-bad/50 hover:bg-bad/10",
  success: "bg-ok text-white shadow-[0_6px_20px_-8px_rgba(4,120,87,0.6)] hover:brightness-110",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: "sm" | "md" | "lg";
  loading?: boolean;
  icon?: ReactNode;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", loading, icon, className, children, disabled, ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      disabled={disabled || loading}
      className={cn(
        "inline-flex items-center justify-center gap-2 rounded-lg font-medium transition-colors",
        "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60 disabled:cursor-not-allowed disabled:opacity-50",
        size === "sm" ? "h-8 px-3 text-[13px]" : size === "lg" ? "h-11 px-5 text-[15px]" : "h-10 px-4 text-sm",
        variants[variant],
        className,
      )}
      {...props}
    >
      {loading ? <Loader2 className="size-4 animate-spin" aria-hidden /> : icon}
      {children}
    </button>
  );
});

// -- layout -----------------------------------------------------------------------------------------
export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("card-shadow rounded-2xl border border-border bg-surface-1", className)} {...props} />;
}

export function CardHeader({
  title,
  description,
  actions,
  className,
}: {
  title: ReactNode;
  description?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-start justify-between gap-3 border-b border-border px-6 py-4", className)}>
      <div className="min-w-0">
        <h2 className="text-base font-semibold text-fg">{title}</h2>
        {description && <p className="mt-0.5 text-sm text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function PageHeader({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return (
    <div className="mb-8 flex flex-wrap items-end justify-between gap-4">
      <div className="max-w-3xl">
        <h1 className="text-2xl font-semibold tracking-tight text-fg">{title}</h1>
        {description && <p className="mt-1.5 text-[15px] leading-relaxed text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

// -- badges -----------------------------------------------------------------------------------------
export type Tone = "neutral" | "ok" | "warn" | "bad" | "critical" | "info" | "accent";
const tones: Record<Tone, string> = {
  neutral: "bg-surface-3 text-muted border-border",
  ok: "bg-ok/10 text-ok border-ok/30",
  warn: "bg-warn/10 text-warn border-warn/30",
  bad: "bg-bad/10 text-bad border-bad/30",
  critical: "bg-critical/15 text-critical border-critical/40",
  info: "bg-info/10 text-info border-info/30",
  accent: "bg-accent/10 text-accent border-accent/30",
};

export function Badge({ tone = "neutral", className, children, title }: {
  tone?: Tone;
  className?: string;
  children: ReactNode;
  title?: string;
}) {
  return (
    <span
      title={title}
      className={cn(
        "inline-flex items-center gap-1 whitespace-nowrap rounded-full border px-2.5 py-0.5 text-xs font-medium",
        tones[tone],
        className,
      )}
    >
      {children}
    </span>
  );
}

export function Dot({ tone }: { tone: Tone }) {
  const color = {
    neutral: "bg-muted",
    ok: "bg-ok",
    warn: "bg-warn",
    bad: "bg-bad",
    critical: "bg-critical",
    info: "bg-info",
    accent: "bg-accent",
  }[tone];
  return <span className={cn("inline-block size-2 shrink-0 rounded-full", color)} aria-hidden />;
}

// -- forms ------------------------------------------------------------------------------------------
const fieldBase =
  "w-full rounded-lg border border-border bg-surface-1 px-3 text-sm text-fg placeholder:text-muted/70 " +
  "focus:border-accent focus:outline-none focus:ring-1 focus:ring-accent/50 disabled:opacity-60";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(function Input(
  { className, ...props },
  ref,
) {
  return <input ref={ref} className={cn(fieldBase, "h-10", className)} {...props} />;
});

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  function Textarea({ className, ...props }, ref) {
    return <textarea ref={ref} className={cn(fieldBase, "min-h-20 py-2", className)} {...props} />;
  },
);

export function Select({ className, children, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select className={cn(fieldBase, "h-10 pr-8", className)} {...props}>
      {children}
    </select>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="space-y-1.5">
      <label htmlFor={id} className="block text-sm font-medium text-fg">
        {label}
      </label>
      {children(id)}
      {hint && <p className="text-xs text-muted">{hint}</p>}
    </div>
  );
}

export function Toggle({ checked, onChange, label, disabled }: {
  checked: boolean;
  onChange: (value: boolean) => void;
  label: string;
  disabled?: boolean;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      disabled={disabled}
      onClick={() => onChange(!checked)}
      className={cn(
        "relative inline-flex h-5 w-9 shrink-0 items-center rounded-full transition-colors disabled:opacity-50",
        checked ? "bg-accent-strong" : "bg-surface-3",
      )}
    >
      <span className={cn("inline-block size-4 rounded-full bg-white transition-transform", checked ? "translate-x-4" : "translate-x-0.5")} />
    </button>
  );
}

// -- feedback ---------------------------------------------------------------------------------------
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("skeleton-shimmer animate-shimmer rounded-xl", className)} />;
}

export function Spinner({ label }: { label?: string }) {
  const t = useT();
  return (
    <div className="flex items-center justify-center gap-2 py-10 text-sm text-muted" role="status">
      <Loader2 className="size-4 animate-spin" aria-hidden /> {label ?? t("common.loading")}…
    </div>
  );
}

export function EmptyState({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-12 text-center">
      <Inbox className="size-8 text-muted/60" aria-hidden />
      <p className="text-[15px] font-medium text-fg">{title}</p>
      {description && <p className="max-w-md text-sm text-muted">{description}</p>}
      {action}
    </div>
  );
}

export function errorMessage(error: unknown): string {
  if (error instanceof ApiError) return error.message;
  if (error instanceof Error) return error.message;
  return "Something went wrong";
}

export function ErrorState({ error, onRetry }: { error: unknown; onRetry?: () => void }) {
  const t = useT();
  const correlation = error instanceof ApiError ? error.correlationId : undefined;
  return (
    <div className="flex flex-col items-center justify-center gap-2 px-6 py-10 text-center" role="alert">
      <AlertTriangle className="size-7 text-bad" aria-hidden />
      <p className="text-sm font-medium text-fg">{errorMessage(error)}</p>
      {correlation && <p className="font-mono text-[11px] text-muted">{t("common.correlationId")} {correlation}</p>}
      {onRetry && (
        <Button size="sm" onClick={onRetry}>
          {t("common.tryAgain")}
        </Button>
      )}
    </div>
  );
}

export function InlineError({ error }: { error: unknown }) {
  if (!error) return null;
  return (
    <p className="rounded-lg border border-bad/30 bg-bad/10 px-3 py-2 text-sm text-bad" role="alert">
      {errorMessage(error)}
    </p>
  );
}

/** Loading / error / content switch for a TanStack query. */
export function QueryView<T>({ query, children, skeleton }: {
  query: { data: T | undefined; isPending: boolean; error: unknown; refetch: () => unknown };
  children: (data: T) => ReactNode;
  skeleton?: ReactNode;
}) {
  if (query.isPending) return <>{skeleton ?? <Spinner />}</>;
  if (query.error || query.data === undefined) return <ErrorState error={query.error} onRetry={() => query.refetch()} />;
  return <>{children(query.data)}</>;
}

// -- dialog -----------------------------------------------------------------------------------------
export function Dialog({ open, onClose, title, children, footer, wide }: {
  open: boolean;
  onClose: () => void;
  title: string;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const t = useT();
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal?.();
    if (!open && dialog.open) dialog.close?.();
  }, [open]);
  if (!open) return null;
  return (
    <dialog
      ref={ref}
      open
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      aria-label={title}
      className={cn(
        "fixed inset-0 z-50 m-auto max-h-[85vh] w-[calc(100%-2rem)] overflow-hidden rounded-2xl border border-border bg-surface-1 p-0 text-fg shadow-2xl backdrop:bg-slate-900/50",
        wide ? "max-w-3xl" : "max-w-lg",
      )}
    >
      <div className="flex items-center justify-between border-b border-border px-6 py-4">
        <h2 className="text-base font-semibold">{title}</h2>
        <button onClick={onClose} className="rounded p-1 text-muted hover:bg-surface-2 hover:text-fg" aria-label={t("common.close")}>
          <X className="size-4" />
        </button>
      </div>
      <div className="max-h-[65vh] overflow-y-auto px-6 py-5">{children}</div>
      {footer && <div className="flex justify-end gap-2 border-t border-border bg-surface-0/60 px-6 py-3">{footer}</div>}
    </dialog>
  );
}

// -- tabs -------------------------------------------------------------------------------------------
export function Tabs<T extends string>({ value, onChange, items }: {
  value: T;
  onChange: (value: T) => void;
  items: { value: T; label: ReactNode }[];
}) {
  return (
    <div role="tablist" className="flex gap-1 border-b border-border">
      {items.map((item) => (
        <button
          key={item.value}
          role="tab"
          aria-selected={item.value === value}
          onClick={() => onChange(item.value)}
          className={cn(
            "-mb-px border-b-2 px-3 py-2.5 text-sm font-medium transition-colors",
            item.value === value ? "border-accent text-fg" : "border-transparent text-muted hover:text-fg",
          )}
        >
          {item.label}
        </button>
      ))}
    </div>
  );
}

// -- tables -----------------------------------------------------------------------------------------
export function Table({ children, className }: { children: ReactNode; className?: string }) {
  return (
    <div className={cn("overflow-x-auto", className)}>
      <table className="w-full border-collapse text-left text-sm">{children}</table>
    </div>
  );
}

export function Th({ children, className }: { children?: ReactNode; className?: string }) {
  return (
    <th className={cn("border-b border-border bg-surface-0/60 px-4 py-2.5 text-xs font-medium text-muted", className)}>
      {children}
    </th>
  );
}

export function Td({ children, className, colSpan }: { children?: ReactNode; className?: string; colSpan?: number }) {
  return (
    <td colSpan={colSpan} className={cn("border-b border-border/60 px-4 py-3 align-top", className)}>
      {children}
    </td>
  );
}

export function Pagination({ total, limit, offset, onChange }: {
  total: number;
  limit: number;
  offset: number;
  onChange: (offset: number) => void;
}) {
  const t = useT();
  if (total <= limit) return null;
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.ceil(total / limit);
  return (
    <div className="flex items-center justify-between px-4 py-3 text-sm text-muted">
      <span>{t("common.range", { from: offset + 1, to: Math.min(offset + limit, total), total })}</span>
      <div className="flex gap-2">
        <Button size="sm" variant="ghost" disabled={page <= 1} onClick={() => onChange(Math.max(0, offset - limit))}>
          {t("common.previous")}
        </Button>
        <Button size="sm" variant="ghost" disabled={page >= pages} onClick={() => onChange(offset + limit)}>
          {t("common.next")}
        </Button>
      </div>
    </div>
  );
}

export function KeyValue({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-2 text-sm">
      {items.map(([key, value]) => (
        <div key={key} className="contents">
          <dt className="text-muted">{key}</dt>
          <dd className="min-w-0 break-words text-fg">{value}</dd>
        </div>
      ))}
    </dl>
  );
}

// -- explanations -----------------------------------------------------------------------------------
/** A "?" next to a term; hovering or focusing it shows a plain-language explanation. */
export function InfoTip({ text, className }: { text: string; className?: string }) {
  return (
    <span className={cn("group relative inline-flex align-middle", className)}>
      <button type="button" className="rounded-full text-muted hover:text-fg focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-accent/60" aria-label={text}>
        <CircleHelp className="size-3.5" aria-hidden />
      </button>
      <span
        role="tooltip"
        className="pointer-events-none absolute bottom-full left-1/2 z-30 mb-2 w-64 -translate-x-1/2 rounded-lg bg-slate-900 px-3 py-2 text-xs font-normal leading-relaxed text-white opacity-0 shadow-lg transition-opacity group-focus-within:opacity-100 group-hover:opacity-100"
      >
        {text}
      </span>
    </span>
  );
}

export type CalloutTone = "ok" | "warn" | "bad" | "info" | "neutral";
const calloutTones: Record<CalloutTone, string> = {
  ok: "border-ok/30 bg-ok/[0.07]",
  warn: "border-warn/40 bg-warn/[0.08]",
  bad: "border-bad/30 bg-bad/[0.07]",
  info: "border-accent/30 bg-accent/[0.06]",
  neutral: "border-border bg-surface-0",
};
const calloutIcon: Record<CalloutTone, string> = {
  ok: "bg-ok text-white",
  warn: "bg-warn text-white",
  bad: "bg-bad text-white",
  info: "bg-accent-strong text-white",
  neutral: "bg-surface-3 text-muted",
};

/** A highlighted message: what is going on and what to do about it. */
export function Callout({ tone, icon, title, children, actions, className }: {
  tone: CalloutTone;
  icon?: ReactNode;
  title: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-center gap-4 rounded-2xl border p-5", calloutTones[tone], className)}>
      {icon && <span className={cn("flex size-11 shrink-0 items-center justify-center rounded-full", calloutIcon[tone])}>{icon}</span>}
      <div className="min-w-0 flex-1">
        <p className="text-lg font-semibold text-fg">{title}</p>
        {children && <div className="mt-0.5 text-[15px] leading-relaxed text-muted">{children}</div>}
      </div>
      {actions && <div className="flex flex-wrap gap-2">{actions}</div>}
    </div>
  );
}

/** A collapsed section for detail most people do not need. */
export function Collapsible({ title, hint, children, defaultOpen = false, lazy = false, className }: {
  title: ReactNode;
  hint?: ReactNode;
  children: ReactNode;
  defaultOpen?: boolean;
  /** Render (and so fetch) the content only once it has been opened. */
  lazy?: boolean;
  className?: string;
}) {
  const [opened, setOpened] = useState(defaultOpen);
  return (
    <details
      open={defaultOpen}
      onToggle={(e) => e.currentTarget.open && setOpened(true)}
      className={cn("group rounded-2xl border border-border bg-surface-1", className)}
    >
      <summary className="flex cursor-pointer list-none items-center gap-3 px-6 py-4 [&::-webkit-details-marker]:hidden">
        <ChevronDown className="size-4 text-muted transition-transform group-open:rotate-180" aria-hidden />
        <span className="text-base font-semibold text-fg">{title}</span>
        {hint && <span className="text-sm text-muted">{hint}</span>}
      </summary>
      <div className="border-t border-border px-6 py-5">{!lazy || opened ? children : null}</div>
    </details>
  );
}

export interface Step {
  label: string;
  detail?: string;
}

/** Horizontal progress through the stages of a process; ``current`` is the active index. */
export function Stepper({ steps, current, failed, compact }: { steps: Step[]; current: number; failed?: boolean; compact?: boolean }) {
  return (
    <ol className={cn("flex w-full items-start", compact ? "gap-1" : "gap-2")}>
      {steps.map((step, index) => {
        const done = index < current;
        const active = index === current;
        return (
          <li key={step.label} className="flex min-w-0 flex-1 flex-col gap-1.5">
            <div className={cn("relative h-1.5 overflow-hidden rounded-full", done ? "bg-ok" : active ? (failed ? "bg-bad" : "bg-brand") : "bg-surface-3")}>
              {active && !failed && <span className="skeleton-shimmer animate-shimmer absolute inset-0 opacity-40 mix-blend-overlay" aria-hidden />}
            </div>
            {!compact && (
              <div className="flex items-start gap-1.5">
                <span
                  className={cn(
                    "mt-0.5 flex size-4 shrink-0 items-center justify-center rounded-full text-[10px] font-semibold",
                    done ? "bg-ok text-white" : active ? (failed ? "bg-bad text-white" : "bg-brand text-white ring-4 ring-accent-strong/15") : "bg-surface-3 text-muted",
                  )}
                >
                  {done ? <Check className="size-3" aria-hidden /> : index + 1}
                </span>
                <span className="min-w-0">
                  <span className={cn("block text-sm leading-tight", active ? "font-semibold text-fg" : done ? "text-fg" : "text-muted")}>{step.label}</span>
                  {step.detail && <span className="block text-xs text-muted">{step.detail}</span>}
                </span>
              </div>
            )}
          </li>
        );
      })}
    </ol>
  );
}

/** A small titled block of text, used for "What happened", "Why", ... sections. */
export function Section({ title, tip, children, className }: { title: string; tip?: string; children: ReactNode; className?: string }) {
  return (
    <section className={className}>
      <h3 className="flex items-center gap-1.5 text-sm font-semibold uppercase tracking-wide text-muted">
        {title}
        {tip && <InfoTip text={tip} />}
      </h3>
      <div className="mt-2 text-[15px] leading-relaxed text-fg">{children}</div>
    </section>
  );
}

// -- visual building blocks ---------------------------------------------------------------------------
const orbColors: Record<CalloutTone, string> = {
  ok: "bg-ok",
  warn: "bg-warn",
  bad: "bg-bad",
  info: "bg-accent-strong",
  neutral: "bg-muted",
};

/** A glowing status light with an expanding ring, the "heartbeat" of a status. */
export function StatusOrb({ tone, size = "lg", children }: { tone: CalloutTone; size?: "sm" | "lg"; children?: ReactNode }) {
  const big = size === "lg";
  return (
    <span className={cn("relative inline-flex shrink-0 items-center justify-center", big ? "size-16" : "size-3")} aria-hidden>
      <span className={cn("absolute inset-0 rounded-full animate-pulse-ring", orbColors[tone])} />
      <span
        className={cn(
          "relative inline-flex items-center justify-center rounded-full text-white",
          orbColors[tone],
          big ? "size-16 shadow-[0_0_40px_-6px_currentColor]" : "size-3",
        )}
      >
        {children}
      </span>
    </span>
  );
}

/** A ring that fills to ``value / max`` with a label in the middle. */
export function RadialGauge({ value, max, label, sublabel, tone = "ok", size = 132 }: {
  value: number;
  max: number;
  label: ReactNode;
  sublabel?: ReactNode;
  tone?: "ok" | "warn" | "bad" | "brand";
  size?: number;
}) {
  const stroke = 10;
  const radius = (size - stroke) / 2;
  const circumference = 2 * Math.PI * radius;
  const ratio = max > 0 ? Math.min(1, Math.max(0, value / max)) : 0;
  const id = useId();
  const colors = {
    ok: ["var(--color-ok)", "var(--color-brand-2)"],
    warn: ["var(--color-warn)", "#f97316"],
    bad: ["var(--color-bad)", "var(--color-critical)"],
    brand: ["var(--color-accent-strong)", "var(--color-brand-2)"],
  }[tone];
  return (
    <div className="relative inline-flex items-center justify-center" style={{ width: size, height: size }}>
      <svg width={size} height={size} className="-rotate-90" aria-hidden>
        <defs>
          <linearGradient id={id} x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stopColor={colors[0]} />
            <stop offset="100%" stopColor={colors[1]} />
          </linearGradient>
        </defs>
        <circle cx={size / 2} cy={size / 2} r={radius} fill="none" stroke="var(--color-surface-3)" strokeWidth={stroke} />
        <circle
          cx={size / 2}
          cy={size / 2}
          r={radius}
          fill="none"
          stroke={`url(#${id})`}
          strokeWidth={stroke}
          strokeLinecap="round"
          strokeDasharray={circumference}
          strokeDashoffset={circumference * (1 - ratio)}
          style={{ transition: "stroke-dashoffset 1s cubic-bezier(0.22, 1, 0.36, 1)" }}
        />
      </svg>
      <div className="absolute inset-0 flex flex-col items-center justify-center text-center">
        <span className="text-2xl font-semibold tabular-nums">{label}</span>
        {sublabel && <span className="text-xs text-muted">{sublabel}</span>}
      </div>
    </div>
  );
}

/** A tiny trend line without axes. */
export function Sparkline({ values, tone = "brand", height = 36, className }: {
  values: number[];
  tone?: "brand" | "ok" | "warn" | "bad";
  height?: number;
  className?: string;
}) {
  const id = useId();
  const width = 120;
  if (values.length < 2) return <div className={cn("h-9", className)} aria-hidden />;
  const max = Math.max(...values, 1e-9);
  const min = Math.min(...values, 0);
  const span = max - min || 1;
  const line = values
    .map((v, i) => {
      const x = (i / (values.length - 1)) * width;
      const y = height - 3 - ((v - min) / span) * (height - 6);
      return `${i ? "L" : "M"}${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(" ");
  const color = { brand: "var(--color-accent-strong)", ok: "var(--color-ok)", warn: "var(--color-warn)", bad: "var(--color-bad)" }[tone];
  return (
    <svg viewBox={`0 0 ${width} ${height}`} preserveAspectRatio="none" className={cn("h-9 w-full", className)} aria-hidden>
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor={color} stopOpacity={0.28} />
          <stop offset="100%" stopColor={color} stopOpacity={0} />
        </linearGradient>
      </defs>
      <path d={`${line} L${width},${height} L0,${height} Z`} fill={`url(#${id})`} />
      <path d={line} fill="none" stroke={color} strokeWidth={1.8} strokeLinejoin="round" strokeLinecap="round" vectorEffect="non-scaling-stroke" />
    </svg>
  );
}

/** Counts up to ``value`` once, for headline numbers. */
export function AnimatedNumber({ value, format = (n) => Math.round(n).toLocaleString() }: { value: number; format?: (n: number) => string }) {
  const [shown, setShown] = useState(0);
  useEffect(() => {
    if (typeof window === "undefined" || window.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      setShown(value);
      return;
    }
    let frame = 0;
    const start = performance.now();
    const from = 0;
    const tick = (now: number) => {
      const t = Math.min(1, (now - start) / 900);
      const eased = 1 - Math.pow(1 - t, 3);
      setShown(from + (value - from) * eased);
      if (t < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value]);
  return <>{format(shown)}</>;
}

/** A rounded square icon on a soft brand tint. */
export function IconTile({ children, tone = "brand", className }: { children: ReactNode; tone?: "brand" | "ok" | "warn" | "bad" | "neutral"; className?: string }) {
  const tones = {
    brand: "bg-accent-strong/10 text-accent",
    ok: "bg-ok/10 text-ok",
    warn: "bg-warn/10 text-warn",
    bad: "bg-bad/10 text-bad",
    neutral: "bg-surface-2 text-muted",
  };
  return <span className={cn("flex size-10 shrink-0 items-center justify-center rounded-xl", tones[tone], className)}>{children}</span>;
}
