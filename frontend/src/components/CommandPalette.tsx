// ⌘K / Ctrl+K: jump to any page or incident from the keyboard.

import { useQuery } from "@tanstack/react-query";
import { CornerDownLeft, type LucideIcon, Search, Siren } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";

import { incidents } from "@/api/endpoints";
import { useT } from "@/i18n";
import { cn } from "@/lib/cn";
import { STATUS_KEYS } from "@/lib/narrative";

export interface PaletteItem {
  id: string;
  label: string;
  hint?: string;
  icon: LucideIcon;
  to: string;
}

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), ms);
    return () => clearTimeout(timer);
  }, [value, ms]);
  return debounced;
}

export function CommandPalette({ open, onClose, pages }: { open: boolean; onClose: () => void; pages: PaletteItem[] }) {
  const t = useT();
  const navigate = useNavigate();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const q = useDebounced(query.trim(), 200);
  const found = useQuery({
    queryKey: ["incidents", "palette", q],
    queryFn: () => incidents.search({ q, limit: 5 }),
    enabled: open && q.length >= 2,
  });

  const items = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const pageItems = pages.filter((p) => !needle || p.label.toLowerCase().includes(needle) || p.hint?.toLowerCase().includes(needle));
    const incidentItems: PaletteItem[] = (found.data?.items ?? []).map((i) => ({
      id: i.id,
      label: i.title,
      hint: `${i.key} · ${t(STATUS_KEYS[i.status])}`,
      icon: Siren,
      to: `/incidents/${i.id}`,
    }));
    return [...pageItems, ...incidentItems];
  }, [query, pages, found.data, t]);

  useEffect(() => {
    if (open) {
      setQuery("");
      setActive(0);
      setTimeout(() => input.current?.focus(), 0);
    }
  }, [open]);
  useEffect(() => setActive(0), [query]);

  if (!open) return null;
  const go = (item: PaletteItem | undefined) => {
    if (!item) return;
    onClose();
    navigate(item.to);
  };
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center bg-slate-900/40 px-4 pt-[12vh] backdrop-blur-sm" onMouseDown={onClose}>
      <div
        role="dialog"
        aria-label={t("palette.title")}
        className="card-shadow animate-fade-up w-full max-w-xl overflow-hidden rounded-2xl border border-border bg-surface-1"
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="flex items-center gap-3 border-b border-border px-4">
          <Search className="size-5 text-muted" aria-hidden />
          <input
            ref={input}
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Escape") onClose();
              if (e.key === "ArrowDown") {
                e.preventDefault();
                setActive((a) => Math.min(items.length - 1, a + 1));
              }
              if (e.key === "ArrowUp") {
                e.preventDefault();
                setActive((a) => Math.max(0, a - 1));
              }
              if (e.key === "Enter") go(items[active]);
            }}
            placeholder={t("palette.placeholder")}
            aria-label={t("palette.placeholder")}
            className="h-14 flex-1 bg-transparent text-base text-fg placeholder:text-muted focus:outline-none"
          />
          <kbd className="rounded-md border border-border px-1.5 py-0.5 text-xs text-muted">Esc</kbd>
        </div>
        <ul className="max-h-80 overflow-y-auto p-2" role="listbox">
          {items.length === 0 && <li className="px-3 py-8 text-center text-sm text-muted">{t("palette.empty")}</li>}
          {items.map((item, index) => (
            <li key={`${item.to}-${item.id}`} role="option" aria-selected={index === active}>
              <button
                onMouseEnter={() => setActive(index)}
                onClick={() => go(item)}
                className={cn(
                  "flex w-full items-center gap-3 rounded-xl px-3 py-2.5 text-left",
                  index === active ? "bg-accent-strong/10 text-fg" : "text-fg/90",
                )}
              >
                <item.icon className={cn("size-[18px] shrink-0", index === active ? "text-accent" : "text-muted")} aria-hidden />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">{item.label}</span>
                  {item.hint && <span className="block truncate text-xs text-muted">{item.hint}</span>}
                </span>
                {index === active && <CornerDownLeft className="size-4 text-muted" aria-hidden />}
              </button>
            </li>
          ))}
        </ul>
        <p className="border-t border-border bg-surface-0/60 px-4 py-2 text-xs text-muted">{t("palette.hint")}</p>
      </div>
    </div>
  );
}
