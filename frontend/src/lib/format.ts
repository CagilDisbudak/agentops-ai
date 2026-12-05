// Formatting helpers. Every function accepts null/undefined and renders "–" for missing values.
// The language follows the UI language (set by the I18nProvider).

const DASH = "–";
let language: "en" | "tr" = "en";
const LOCALES = { en: "en-GB", tr: "tr-TR" } as const;
const WORDS = {
  en: { now: "just now", ago: "{n} ago", in: "in {n}", soon: "now", m: "m", h: "h", d: "d", s: "s" },
  tr: { now: "az önce", ago: "{n} önce", in: "{n} içinde", soon: "şimdi", m: " dk", h: " sa", d: " gün", s: " sn" },
} as const;

export function setFormatLanguage(next: "en" | "tr"): void {
  language = next;
}

function words() {
  return WORDS[language];
}

export function formatDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return DASH;
  if (seconds < 1) return `${Math.round(seconds * 1000)} ms`;
  const w = words();
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} ${w.s}`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}${w.m} ${Math.round(seconds % 60)}${w.s}`;
  const hours = Math.floor(minutes / 60);
  if (hours < 48) return `${hours}${w.h} ${minutes % 60}${w.m}`;
  return `${Math.floor(hours / 24)}${w.d} ${hours % 24}${w.h}`;
}

export function formatNumber(value: number | null | undefined, digits = 0): string {
  if (value === null || value === undefined || Number.isNaN(value)) return DASH;
  return value.toLocaleString(LOCALES[language], { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

export function formatCompact(value: number | null | undefined): string {
  if (value === null || value === undefined) return DASH;
  return Intl.NumberFormat(LOCALES[language], { notation: "compact", maximumFractionDigits: 1 }).format(value);
}

export function formatPercent(ratio: number | null | undefined, digits = 1): string {
  if (ratio === null || ratio === undefined || Number.isNaN(ratio)) return DASH;
  return `${(ratio * 100).toFixed(digits)}%`;
}

export function formatBytes(bytes: number | null | undefined): string {
  if (bytes === null || bytes === undefined) return DASH;
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(unit === 0 ? 0 : 1)} ${units[unit]}`;
}

export function formatTime(iso: string | null | undefined): string {
  if (!iso) return DASH;
  return new Date(iso).toLocaleTimeString(LOCALES[language], { hour12: false });
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return DASH;
  return new Date(iso).toLocaleString(LOCALES[language], { hour12: false, dateStyle: "medium", timeStyle: "short" });
}

export function timeAgo(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return DASH;
  const seconds = Math.max(0, (now - new Date(iso).getTime()) / 1000);
  const w = words();
  if (seconds < 45) return w.now;
  const n =
    seconds < 3600
      ? `${Math.round(seconds / 60)}${w.m}`
      : seconds < 86_400
        ? `${Math.round(seconds / 3600)}${w.h}`
        : `${Math.round(seconds / 86_400)}${w.d}`;
  return w.ago.replace("{n}", n);
}

export function humanize(identifier: string): string {
  return identifier.replace(/[_.]/g, " ").replace(/^\w/, (c) => c.toUpperCase());
}

export function timeUntil(iso: string | null | undefined, now: number = Date.now()): string {
  if (!iso) return DASH;
  const seconds = (new Date(iso).getTime() - now) / 1000;
  const w = words();
  if (seconds <= 0) return w.soon;
  const n =
    seconds < 90 ? `${Math.round(seconds)}${w.s}` : seconds < 5400 ? `${Math.round(seconds / 60)}${w.m}` : `${Math.round(seconds / 3600)}${w.h}`;
  return w.in.replace("{n}", n);
}
