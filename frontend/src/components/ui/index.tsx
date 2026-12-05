// Small, dependency-free UI primitives (Tailwind classes composed with `cn`). See index.css for the visual system.

import { AlertTriangle, Check, ChevronRight, CircleHelp, Loader2, X } from "lucide-react";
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

import { Link } from "react-router";

import { ApiError } from "@/api/client";
import { useT } from "@/i18n";
import { cn } from "@/lib/cn";

// -- buttons ----------------------------------------------------------------------------------------
type Variant = "primary" | "secondary" | "ghost" | "danger" | "success";
const variants: Record<Variant, string> = {
  primary: "bg-primary text-primary-fg hover:opacity-90",
  secondary: "border border-border bg-surface-1 text-fg hover:bg-surface-2",
  ghost: "text-muted hover:bg-surface-2 hover:text-fg",
  danger: "border border-border bg-surface-1 text-bad hover:border-bad/40 hover:bg-bad/5",
  success: "bg-ok text-white hover:opacity-90 dark:text-black",
};

export interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: Variant;
  size?: "sm" | "md" | "lg";
  loading?: boolean;
  icon?: ReactNode;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", size = "md", loading, icon, className, children, disabled, type = "button", ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      disabled={disabled || loading}
      className={cn(
        "inline-flex shrink-0 items-center justify-center gap-1.5 whitespace-nowrap rounded-md font-medium transition-colors",
        "disabled:cursor-not-allowed disabled:opacity-50 [&_svg]:size-4",
        size === "sm" ? "h-7 px-2.5 text-xs [&_svg]:size-3.5" : size === "lg" ? "h-9 px-4 text-sm" : "h-8 px-3 text-[13px]",
        variants[variant],
        className,
      )}
      {...props}
    >
      {loading ? <Loader2 className="animate-spin" aria-hidden /> : icon}
      {children}
    </button>
  );
});

// -- layout -----------------------------------------------------------------------------------------
export function Card({ className, ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("rounded-lg border border-border bg-surface-1", className)} {...props} />;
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
    <div className={cn("flex min-h-11 flex-wrap items-center justify-between gap-x-3 gap-y-1 border-b border-border px-4 py-2.5", className)}>
      <div className="min-w-0">
        <h2 className="text-sm font-semibold text-fg">{title}</h2>
        {description && <p className="text-[13px] text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

export function PageHeader({ title, description, actions }: { title: string; description?: string; actions?: ReactNode }) {
  return (
    <div className="mb-5 flex flex-wrap items-start justify-between gap-3">
      <div className="max-w-3xl">
        <h1 className="text-xl font-semibold tracking-tight text-fg">{title}</h1>
        {description && <p className="mt-0.5 text-[13px] text-muted">{description}</p>}
      </div>
      {actions && <div className="flex flex-wrap items-center gap-2">{actions}</div>}
    </div>
  );
}

/** A thin link that reads as navigation inside a card header. */
export function HeaderLink({ to, children, onClick }: { to?: string; children: ReactNode; onClick?: () => void }) {
  const className = "inline-flex items-center gap-0.5 text-[13px] text-muted hover:text-fg";
  if (to) {
    return (
      <Link to={to} className={className} onClick={onClick}>
        {children}
        <ChevronRight className="size-3.5" aria-hidden />
      </Link>
    );
  }
  return (
    <button type="button" className={className} onClick={onClick}>
      {children}
      <ChevronRight className="size-3.5" aria-hidden />
    </button>
  );
}

// -- status -----------------------------------------------------------------------------------------
export type Tone = "neutral" | "ok" | "warn" | "bad" | "critical" | "info" | "accent";
const dotColor: Record<Tone, string> = {
  neutral: "bg-muted/60",
  ok: "bg-ok",
  warn: "bg-warn",
  bad: "bg-bad",
  critical: "bg-critical",
  info: "bg-info",
  accent: "bg-accent",
};
const textColor: Record<Tone, string> = {
  neutral: "text-muted",
  ok: "text-ok",
  warn: "text-warn",
  bad: "text-bad",
  critical: "text-critical",
  info: "text-info",
  accent: "text-accent",
};

export function Dot({ tone, className }: { tone: Tone; className?: string }) {
  return <span className={cn("inline-block size-2 shrink-0 rounded-full", dotColor[tone], className)} aria-hidden />;
}

/** A status shown as a coloured dot and a plain label. */
export function StatusText({ tone, children, className, title }: { tone: Tone; children: ReactNode; className?: string; title?: string }) {
  return (
    <span title={title} className={cn("inline-flex items-center gap-1.5 whitespace-nowrap text-[13px] text-fg", className)}>
      <Dot tone={tone} />
      {children}
    </span>
  );
}

/** A small tag: subtle background, coloured text only when the tone carries meaning. */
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
        "inline-flex items-center gap-1 whitespace-nowrap rounded px-1.5 py-px text-xs font-medium",
        tone === "neutral" ? "bg-surface-2 text-muted" : cn("bg-current/10", textColor[tone]),
        className,
      )}
    >
      {children}
    </span>
  );
}

// -- forms ------------------------------------------------------------------------------------------
const fieldBase =
  "w-full rounded-md border border-border bg-surface-1 px-2.5 text-[13px] text-fg placeholder:text-muted/70 " +
  "focus:border-accent/60 focus:outline-none focus:ring-2 focus:ring-accent/15 disabled:opacity-60";

export const Input = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(function Input(
  { className, ...props },
  ref,
) {
  return <input ref={ref} className={cn(fieldBase, "h-8", className)} {...props} />;
});

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaHTMLAttributes<HTMLTextAreaElement>>(
  function Textarea({ className, ...props }, ref) {
    return <textarea ref={ref} className={cn(fieldBase, "min-h-20 py-1.5", className)} {...props} />;
  },
);

export function Select({ className, children, ...props }: SelectHTMLAttributes<HTMLSelectElement>) {
  return (
    <select className={cn(fieldBase, "h-8 pr-7", className)} {...props}>
      {children}
    </select>
  );
}

export function Field({ label, hint, children }: { label: string; hint?: string; children: (id: string) => ReactNode }) {
  const id = useId();
  return (
    <div className="space-y-1">
      <label htmlFor={id} className="block text-[13px] font-medium text-fg">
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
        "relative inline-flex h-[18px] w-8 shrink-0 items-center rounded-full transition-colors disabled:opacity-50",
        checked ? "bg-primary" : "bg-surface-3",
      )}
    >
      <span className={cn("inline-block size-3.5 rounded-full bg-surface-1 transition-transform", checked ? "translate-x-4" : "translate-x-0.5")} />
    </button>
  );
}

// -- feedback ---------------------------------------------------------------------------------------
export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("animate-pulse rounded-md bg-surface-2", className)} />;
}

export function Spinner({ label }: { label?: string }) {
  const t = useT();
  return (
    <div className="flex items-center justify-center gap-2 py-8 text-[13px] text-muted" role="status">
      <Loader2 className="size-4 animate-spin" aria-hidden /> {label ?? t("common.loading")}…
    </div>
  );
}

export function EmptyState({ title, description, action }: { title: string; description?: string; action?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center gap-1 px-6 py-10 text-center">
      <p className="text-sm font-medium text-fg">{title}</p>
      {description && <p className="max-w-md text-[13px] text-muted">{description}</p>}
      {action && <div className="mt-2">{action}</div>}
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
    <div className="flex flex-col items-center justify-center gap-1.5 px-6 py-8 text-center" role="alert">
      <AlertTriangle className="size-5 text-bad" aria-hidden />
      <p className="text-[13px] font-medium text-fg">{errorMessage(error)}</p>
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
    <p className="rounded-md border border-bad/30 bg-bad/5 px-3 py-2 text-[13px] text-bad" role="alert">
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
    if (!dialog || !open || dialog.open) return;
    // Modal: dims the page, traps focus and keeps the rest of the page inert while the dialog is open.
    // The `open` attribute must not be rendered by React, otherwise showModal() is never reached.
    if (typeof dialog.showModal === "function") dialog.showModal();
    else dialog.setAttribute("open", "");
  }, [open]);
  if (!open) return null;
  return (
    <dialog
      ref={ref}
      onCancel={(e) => {
        e.preventDefault();
        onClose();
      }}
      aria-label={title}
      className={cn(
        "fixed inset-0 z-50 m-auto max-h-[85vh] w-[calc(100%-2rem)] overflow-hidden rounded-lg border border-border bg-surface-1 p-0 text-fg shadow-xl backdrop:bg-black/40",
        wide ? "max-w-3xl" : "max-w-md",
      )}
    >
      <div className="flex items-center justify-between border-b border-border px-5 py-3">
        <h2 className="text-sm font-semibold">{title}</h2>
        <button onClick={onClose} className="rounded p-1 text-muted hover:bg-surface-2 hover:text-fg" aria-label={t("common.close")}>
          <X className="size-4" />
        </button>
      </div>
      <div className="max-h-[65vh] overflow-y-auto px-5 py-4">{children}</div>
      {footer && <div className="flex justify-end gap-2 border-t border-border px-5 py-3">{footer}</div>}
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
    <div role="tablist" className="flex gap-4 border-b border-border">
      {items.map((item) => (
        <button
          key={item.value}
          role="tab"
          aria-selected={item.value === value}
          onClick={() => onChange(item.value)}
          className={cn(
            "-mb-px border-b-2 py-2 text-[13px] font-medium transition-colors",
            item.value === value ? "border-fg text-fg" : "border-transparent text-muted hover:text-fg",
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
      <table className="w-full border-collapse text-left text-[13px]">{children}</table>
    </div>
  );
}

export function Th({ children, className }: { children?: ReactNode; className?: string }) {
  return (
    <th className={cn("h-9 whitespace-nowrap border-b border-border px-3 text-xs font-medium text-muted first:pl-4 last:pr-4", className)}>
      {children}
    </th>
  );
}

export function Td({ children, className, colSpan }: { children?: ReactNode; className?: string; colSpan?: number }) {
  return (
    <td colSpan={colSpan} className={cn("border-b border-border px-3 py-2.5 align-middle first:pl-4 last:pr-4 [tr:last-child_&]:border-b-0", className)}>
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
    <div className="flex items-center justify-between border-t border-border px-4 py-2 text-[13px] text-muted">
      <span>{t("common.range", { from: offset + 1, to: Math.min(offset + limit, total), total })}</span>
      <div className="flex gap-1">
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
    <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-1.5 text-[13px]">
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
      <button type="button" className="rounded-full text-muted/70 hover:text-fg" aria-label={text}>
        <CircleHelp className="size-3.5" aria-hidden />
      </button>
      <span
        role="tooltip"
        className="pointer-events-none absolute bottom-full left-1/2 z-30 mb-1.5 w-60 -translate-x-1/2 rounded-md bg-fg px-2.5 py-1.5 text-xs font-normal normal-case leading-relaxed tracking-normal text-surface-1 opacity-0 shadow-md transition-opacity group-focus-within:opacity-100 group-hover:opacity-100"
      >
        {text}
      </span>
    </span>
  );
}

export type CalloutTone = "ok" | "warn" | "bad" | "info" | "neutral";
const calloutBar: Record<CalloutTone, string> = {
  ok: "border-l-ok",
  warn: "border-l-warn",
  bad: "border-l-bad",
  info: "border-l-info",
  neutral: "border-l-border",
};

/** A one-line message with a coloured edge: what is going on and what to do about it. */
export function Callout({ tone, icon, title, children, actions, className }: {
  tone: CalloutTone;
  icon?: ReactNode;
  title: ReactNode;
  children?: ReactNode;
  actions?: ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-wrap items-center gap-x-4 gap-y-2 rounded-lg border border-l-[3px] border-border bg-surface-1 px-4 py-3", calloutBar[tone], className)}>
      {icon && <span className={cn("shrink-0 [&_svg]:size-4", tone === "neutral" ? "text-muted" : textColor[tone])}>{icon}</span>}
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium text-fg">{title}</p>
        {children && <div className="text-[13px] text-muted">{children}</div>}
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
      className={cn("group rounded-lg border border-border bg-surface-1", className)}
    >
      <summary className="flex cursor-pointer list-none items-center gap-2 px-4 py-2.5 [&::-webkit-details-marker]:hidden">
        <ChevronRight className="size-4 text-muted transition-transform group-open:rotate-90" aria-hidden />
        <span className="text-sm font-semibold text-fg">{title}</span>
        {hint && <span className="text-[13px] text-muted">{hint}</span>}
      </summary>
      <div className="border-t border-border p-4">{!lazy || opened ? children : null}</div>
    </details>
  );
}

export interface Step {
  label: string;
  detail?: string;
}

/** Progress through the stages of a process; ``current`` is the active index. */
export function Stepper({ steps, current, failed }: { steps: Step[]; current: number; failed?: boolean }) {
  return (
    <ol className="flex flex-wrap items-center gap-x-2 gap-y-1.5">
      {steps.map((step, index) => {
        const done = index < current;
        const active = index === current;
        return (
          <li key={step.label} className="flex items-center gap-2" aria-current={active ? "step" : undefined}>
            {index > 0 && <span className={cn("h-px w-6 sm:w-10", done || active ? "bg-fg/40" : "bg-border")} aria-hidden />}
            <span
              className={cn(
                "flex size-[18px] shrink-0 items-center justify-center rounded-full border text-[10px] font-semibold",
                done && "border-fg bg-fg text-surface-1",
                active && (failed ? "border-bad bg-bad text-white" : "border-fg text-fg"),
                !done && !active && "border-border text-muted",
              )}
            >
              {done ? <Check className="size-3" aria-hidden /> : index + 1}
            </span>
            <span className={cn("whitespace-nowrap text-[13px]", active ? "font-medium text-fg" : done ? "text-fg" : "text-muted")}>{step.label}</span>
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
      <h3 className="flex items-center gap-1 text-xs font-medium text-muted">
        {title}
        {tip && <InfoTip text={tip} />}
      </h3>
      <div className="mt-1 text-sm leading-relaxed text-fg">{children}</div>
    </section>
  );
}

/** A small horizontal bar for a 0–1 ratio (confidence, utilisation). */
export function Meter({ value, tone = "neutral", className }: { value: number; tone?: Tone; className?: string }) {
  const ratio = Math.min(1, Math.max(0, value));
  return (
    <span className={cn("block h-1.5 w-full overflow-hidden rounded-full bg-surface-3", className)} aria-hidden>
      <span className={cn("block h-full rounded-full", tone === "neutral" ? "bg-fg/70" : dotColor[tone])} style={{ width: `${ratio * 100}%` }} />
    </span>
  );
}
