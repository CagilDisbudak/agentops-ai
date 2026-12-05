import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Bell,
  BookOpen,
  Bot,
  CheckCheck,
  ClipboardCheck,
  LayoutDashboard,
  Languages,
  LogOut,
  type LucideIcon,
  Menu,
  Moon,
  ScrollText,
  Search,
  Server,
  Settings,
  ShieldCheck,
  Siren,
  Sun,
  Wrench,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router";

import { approvals, keys, notifications as notificationsApi } from "@/api/endpoints";
import type { Notification } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { CommandPalette, type PaletteItem } from "@/components/CommandPalette";
import { Dot } from "@/components/ui";
import { severityTone } from "@/components/badges";
import { socket } from "@/hooks/socket";
import { useChannel, useLiveInvalidate, useSocketState } from "@/hooks/useLive";
import { LANGUAGES, type MessageKey, useI18n, useT } from "@/i18n";
import { cn } from "@/lib/cn";
import { timeAgo } from "@/lib/format";
import { P } from "@/lib/permissions";
import { useTheme } from "@/theme";

interface NavItem {
  to: string;
  label: MessageKey;
  hint: MessageKey;
  icon: LucideIcon;
  permission?: string;
  badge?: "pendingApprovals";
}

const NAV: { section: MessageKey; items: NavItem[] }[] = [
  {
    section: "nav.section.respond",
    items: [
      { to: "/", label: "nav.home", hint: "nav.home.hint", icon: LayoutDashboard },
      { to: "/incidents", label: "nav.incidents", hint: "nav.incidents.hint", icon: Siren },
      { to: "/approvals", label: "nav.decisions", hint: "nav.decisions.hint", icon: ClipboardCheck, badge: "pendingApprovals" },
    ],
  },
  {
    section: "nav.section.observe",
    items: [
      { to: "/services", label: "nav.services", hint: "nav.services.hint", icon: Server },
      { to: "/logs", label: "nav.logs", hint: "nav.logs.hint", icon: ScrollText },
    ],
  },
  {
    section: "nav.section.ai",
    items: [
      { to: "/agent", label: "nav.agent", hint: "nav.agent.hint", icon: Bot },
      { to: "/knowledge", label: "nav.knowledge", hint: "nav.knowledge.hint", icon: BookOpen },
      { to: "/mcp", label: "nav.tools", hint: "nav.tools.hint", icon: Wrench },
    ],
  },
  {
    section: "nav.section.admin",
    items: [
      { to: "/audit", label: "nav.audit", hint: "nav.audit.hint", icon: ShieldCheck, permission: P.auditRead },
      { to: "/settings", label: "nav.settings", hint: "nav.settings.hint", icon: Settings },
    ],
  },
];

/** The product mark: a plain square with a pulse line, no gradient. */
export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("flex size-6 items-center justify-center rounded-md bg-primary text-primary-fg", className)} aria-hidden>
      <Activity className="size-3.5" strokeWidth={2.5} />
    </span>
  );
}

function initials(name: string): string {
  const parts = name.split(/[\s@.]+/).filter(Boolean);
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

function usePendingApprovals(): number {
  useLiveInvalidate(["approvals"], [["approvals", "pending-count"]]);
  const pending = useQuery({
    queryKey: ["approvals", "pending-count"],
    queryFn: () => approvals.list({ status: "pending", limit: 1 }),
    refetchInterval: 30_000,
  });
  return pending.data?.total ?? 0;
}

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { can } = useAuth();
  const t = useT();
  const pending = usePendingApprovals();
  return (
    <nav className="flex h-full flex-col gap-5 overflow-y-auto px-2.5 pb-4" aria-label={t("nav.main")}>
      <Link to="/" className="flex h-12 shrink-0 items-center gap-2 px-2" onClick={onNavigate} aria-label="AgentOps">
        <Logo />
        <span className="text-sm font-semibold tracking-tight">AgentOps</span>
      </Link>
      {NAV.map((group) => (
        <div key={group.section} className="space-y-px">
          <p className="px-2 pb-1 text-[11px] font-medium text-muted">{t(group.section)}</p>
          {group.items
            .filter((item) => !item.permission || can(item.permission))
            .map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                onClick={onNavigate}
                title={t(item.hint)}
                className={({ isActive }) =>
                  cn(
                    "group flex h-8 items-center gap-2 rounded-md px-2 text-[13px] transition-colors",
                    isActive ? "bg-surface-2 font-medium text-fg" : "text-fg/80 hover:bg-surface-2/70 hover:text-fg",
                  )
                }
              >
                <item.icon className="size-4 text-muted group-aria-[current=page]:text-fg" aria-hidden />
                <span className="flex-1">{t(item.label)}</span>
                {item.badge === "pendingApprovals" && pending > 0 && (
                  <span className="rounded bg-warn/15 px-1.5 text-xs font-medium tabular-nums text-warn" aria-label={t("nav.pendingBadge", { n: pending })}>
                    {pending}
                  </span>
                )}
              </NavLink>
            ))}
        </div>
      ))}
    </nav>
  );
}

function LanguageSwitch() {
  const { language, setLanguage, t } = useI18n();
  return (
    <label className="flex h-8 items-center gap-1 rounded-md px-1.5 text-muted hover:bg-surface-2">
      <Languages className="hidden size-4 sm:block" aria-hidden />
      <span className="sr-only">{t("header.language")}</span>
      <select
        value={language}
        onChange={(e) => setLanguage(e.target.value as typeof language)}
        className="bg-transparent text-[13px] text-fg focus:outline-none"
        aria-label={t("header.language")}
      >
        {LANGUAGES.map((l) => (
          <option key={l.value} value={l.value}>{l.label}</option>
        ))}
      </select>
    </label>
  );
}

function ThemeToggle() {
  const { theme, toggle } = useTheme();
  const t = useT();
  const label = theme === "light" ? t("header.darkMode") : t("header.lightMode");
  return (
    <button onClick={toggle} className="flex size-8 items-center justify-center rounded-md text-muted hover:bg-surface-2 hover:text-fg" aria-label={label} title={label}>
      {theme === "light" ? <Moon className="size-4" /> : <Sun className="size-4" />}
    </button>
  );
}

function LiveIndicator() {
  const state = useSocketState();
  const t = useT();
  const tone = state === "open" ? "ok" : state === "connecting" ? "warn" : "bad";
  const label = state === "open" ? t("header.live") : state === "connecting" ? t("header.connecting") : t("header.offline");
  return (
    <span className="mr-1 hidden items-center gap-1.5 text-xs text-muted sm:flex" title={t("header.liveHint")}>
      <Dot tone={tone} />
      {label}
    </span>
  );
}

function NotificationBell() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const t = useT();
  const [open, setOpen] = useState(false);
  const panel = useRef<HTMLDivElement>(null);
  const inbox = useQuery({ queryKey: keys.notifications, queryFn: () => notificationsApi.inbox({ limit: 15 }) });
  useChannel("notifications", () => void queryClient.invalidateQueries({ queryKey: keys.notifications }));
  const markRead = useMutation({
    mutationFn: (n: Notification) => notificationsApi.read(n.id),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.notifications }),
  });
  const markAll = useMutation({
    mutationFn: notificationsApi.readAll,
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.notifications }),
  });

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (!panel.current?.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const unread = inbox.data?.unread ?? 0;
  return (
    <div className="relative" ref={panel}>
      <button
        onClick={() => setOpen((v) => !v)}
        className="relative flex size-8 items-center justify-center rounded-md text-muted hover:bg-surface-2 hover:text-fg"
        aria-label={t("header.notifications", { n: unread })}
      >
        <Bell className="size-4" />
        {unread > 0 && <span className="absolute right-1.5 top-1.5 size-1.5 rounded-full bg-bad" aria-hidden />}
      </button>
      {open && (
        <div className="absolute right-0 z-40 mt-1 w-96 max-w-[calc(100vw-2rem)] overflow-hidden rounded-lg border border-border bg-surface-1 shadow-lg">
          <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
            <span className="text-[13px] font-semibold">
              {t("header.notificationsTitle")}
              {unread > 0 && <span className="ml-1.5 font-normal text-muted">{unread}</span>}
            </span>
            <button
              className="flex items-center gap-1 text-xs text-muted hover:text-fg disabled:opacity-40"
              disabled={unread === 0 || markAll.isPending}
              onClick={() => markAll.mutate()}
            >
              <CheckCheck className="size-3.5" /> {t("header.markAllRead")}
            </button>
          </div>
          <ul className="max-h-96 overflow-y-auto">
            {inbox.data?.items.length === 0 && <li className="px-4 py-8 text-center text-sm text-muted">{t("header.noNotifications")}</li>}
            {inbox.error && <li className="px-4 py-6 text-center text-sm text-bad">{t("header.notificationsUnavailable")}</li>}
            {inbox.data?.items.map((n) => (
              <li key={n.id}>
                <button
                  className="flex w-full gap-3 px-4 py-2.5 text-left hover:bg-surface-2"
                  onClick={() => {
                    if (!n.read) markRead.mutate(n);
                    setOpen(false);
                    if (n.incident_id) navigate(`/incidents/${n.incident_id}`);
                  }}
                >
                  <span className="pt-1.5">
                    <Dot tone={n.read ? "neutral" : severityTone[n.severity]} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className={cn("block truncate text-[13px]", n.read ? "text-muted" : "font-medium text-fg")}>{n.title}</span>
                    <span className="line-clamp-2 block text-xs text-muted">{n.body}</span>
                  </span>
                  <span className="shrink-0 pt-0.5 text-[11px] text-muted">{timeAgo(n.created_at)}</span>
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function UserMenu() {
  const { user, logout } = useAuth();
  const t = useT();
  if (!user) return null;
  return (
    <div className="ml-1 flex items-center gap-1 border-l border-border pl-3">
      <span
        className="flex size-6 items-center justify-center rounded-full bg-surface-3 text-[11px] font-semibold text-fg"
        title={`${user.full_name || user.email} · ${t(`role.${user.role}` as MessageKey)}`}
        aria-hidden
      >
        {initials(user.full_name || user.email)}
      </span>
      <span className="hidden px-1.5 text-[13px] text-fg md:inline">{user.full_name || user.email}</span>
      <button onClick={() => void logout()} className="flex size-8 items-center justify-center rounded-md text-muted hover:bg-surface-2 hover:text-fg" aria-label={t("header.signOut")} title={t("header.signOut")}>
        <LogOut className="size-4" />
      </button>
    </div>
  );
}

function usePaletteItems(): PaletteItem[] {
  const { can } = useAuth();
  const t = useT();
  return NAV.flatMap((group) =>
    group.items
      .filter((item) => !item.permission || can(item.permission))
      .map((item) => ({ id: item.to, label: t(item.label), hint: t(item.hint), icon: item.icon, to: item.to })),
  );
}

export function AppShell({ children }: { children?: ReactNode }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  const [paletteOpen, setPaletteOpen] = useState(false);
  const paletteItems = usePaletteItems();
  const t = useT();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setPaletteOpen((v) => !v);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    socket.start();
    return () => socket.stop();
  }, []);
  return (
    <div className="flex h-full">
      <aside className="hidden w-56 shrink-0 border-r border-border bg-surface-0 lg:block">
        <Sidebar />
      </aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/40" onClick={() => setMobileOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64 border-r border-border bg-surface-0">
            <Sidebar onNavigate={() => setMobileOpen(false)} />
          </aside>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-30 flex h-12 shrink-0 items-center justify-between gap-1 border-b border-border bg-surface-1 px-3 sm:px-5">
          <button className="flex size-8 items-center justify-center rounded-md text-muted hover:text-fg lg:hidden" onClick={() => setMobileOpen(true)} aria-label={t("header.openMenu")}>
            <Menu className="size-4" />
          </button>
          <button
            onClick={() => setPaletteOpen(true)}
            className="hidden h-8 w-full max-w-xs items-center gap-2 rounded-md border border-border bg-surface-0 px-2.5 text-[13px] text-muted transition-colors hover:text-fg md:flex"
          >
            <Search className="size-3.5" aria-hidden />
            <span className="flex-1 text-left">{t("palette.open")}</span>
            <kbd className="font-sans text-[11px] text-muted">⌘K</kbd>
          </button>
          <div className="flex-1" />
          <LiveIndicator />
          <LanguageSwitch />
          <ThemeToggle />
          <NotificationBell />
          <UserMenu />
        </header>
        <main className="min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-8">
          <div className="mx-auto max-w-[1180px]">{children ?? <Outlet />}</div>
        </main>
        <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} pages={paletteItems} />
      </div>
    </div>
  );
}
