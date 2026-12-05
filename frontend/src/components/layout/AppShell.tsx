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
    <nav className="flex h-full flex-col gap-6 overflow-y-auto px-3 py-5" aria-label={t("nav.main")}>
      <Link to="/" className="flex items-center gap-3 px-2" onClick={onNavigate}>
        <span className="bg-brand flex size-10 items-center justify-center rounded-xl text-white shadow-[0_8px_24px_-8px_rgba(79,70,229,0.7)]">
          <Activity className="size-5" />
        </span>
        <span>
          <span className="text-gradient block text-lg font-bold tracking-tight">AgentOps</span>
          <span className="block text-xs text-muted">{t("app.tagline")}</span>
        </span>
      </Link>
      {NAV.map((group) => (
        <div key={group.section} className="space-y-0.5">
          <p className="px-2 pb-1 text-xs font-medium text-muted">{t(group.section)}</p>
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
                    "relative flex items-center gap-3 rounded-xl px-3 py-2 text-[15px] transition-all",
                    isActive
                      ? "bg-accent-strong/10 font-semibold text-accent before:absolute before:-left-3 before:top-2 before:bottom-2 before:w-1 before:rounded-r-full before:bg-[linear-gradient(var(--color-accent-strong),var(--color-brand-2))]"
                      : "text-fg/75 hover:bg-surface-2 hover:text-fg",
                  )
                }
              >
                <item.icon className="size-[18px]" aria-hidden />
                <span className="flex-1">{t(item.label)}</span>
                {item.badge === "pendingApprovals" && pending > 0 && (
                  <span className="rounded-full bg-warn px-2 py-0.5 text-xs font-semibold text-white" aria-label={t("nav.pendingBadge", { n: pending })}>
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
    <label className="flex items-center gap-1.5 rounded-lg border border-border bg-surface-1 px-2 text-sm text-muted">
      <Languages className="hidden size-4 sm:block" aria-hidden />
      <span className="sr-only">{t("header.language")}</span>
      <select
        value={language}
        onChange={(e) => setLanguage(e.target.value as typeof language)}
        className="h-8 bg-transparent pr-1 text-sm text-fg focus:outline-none"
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
    <button onClick={toggle} className="rounded-lg p-2 text-muted hover:bg-surface-2 hover:text-fg" aria-label={label} title={label}>
      {theme === "light" ? <Moon className="size-[18px]" /> : <Sun className="size-[18px]" />}
    </button>
  );
}

function LiveIndicator() {
  const state = useSocketState();
  const t = useT();
  const tone = state === "open" ? "ok" : state === "connecting" ? "warn" : "bad";
  const label = state === "open" ? t("header.live") : state === "connecting" ? t("header.connecting") : t("header.offline");
  return (
    <span className="hidden items-center gap-1.5 text-sm text-muted sm:flex" title={t("header.liveHint")}>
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
        className="relative rounded-lg p-2 text-muted hover:bg-surface-2 hover:text-fg"
        aria-label={t("header.notifications", { n: unread })}
      >
        <Bell className="size-[18px]" />
        {unread > 0 && (
          <span className="absolute -right-0.5 -top-0.5 flex min-w-4 items-center justify-center rounded-full bg-bad px-1 text-[10px] font-semibold text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 z-40 mt-2 w-96 max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-border bg-surface-1 shadow-2xl">
          <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
            <span className="text-sm font-semibold">{t("header.notificationsTitle")}</span>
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
                  className={cn("flex w-full gap-3 px-4 py-3 text-left hover:bg-surface-2", !n.read && "bg-accent/5")}
                  onClick={() => {
                    if (!n.read) markRead.mutate(n);
                    setOpen(false);
                    if (n.incident_id) navigate(`/incidents/${n.incident_id}`);
                  }}
                >
                  <span className="pt-1">
                    <Dot tone={n.read ? "neutral" : severityTone[n.severity]} />
                  </span>
                  <span className="min-w-0 flex-1">
                    <span className="block truncate text-sm text-fg">{n.title}</span>
                    <span className="line-clamp-2 block text-xs text-muted">{n.body}</span>
                    <span className="mt-1 block text-[11px] text-muted/80">{timeAgo(n.created_at)}</span>
                  </span>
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
    <div className="flex items-center gap-3">
      <div className="hidden text-right sm:block">
        <div className="text-sm font-medium text-fg">{user.full_name || user.email}</div>
        <div className="text-xs text-muted">{t(`role.${user.role}` as MessageKey)}</div>
      </div>
      <button onClick={() => void logout()} className="rounded-lg p-2 text-muted hover:bg-surface-2 hover:text-fg" aria-label={t("header.signOut")} title={t("header.signOut")}>
        <LogOut className="size-[18px]" />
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
      <aside className="glass hidden w-64 shrink-0 border-r border-border lg:block">
        <Sidebar />
      </aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-slate-900/50" onClick={() => setMobileOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-72 border-r border-border bg-surface-1">
            <Sidebar onNavigate={() => setMobileOpen(false)} />
          </aside>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="glass sticky top-0 z-30 flex h-16 shrink-0 items-center justify-between gap-2 border-b border-border px-4 sm:gap-3 sm:px-6">
          <button className="rounded-md p-2 text-muted hover:text-fg lg:hidden" onClick={() => setMobileOpen(true)} aria-label={t("header.openMenu")}>
            <Menu className="size-5" />
          </button>
          <button
            onClick={() => setPaletteOpen(true)}
            className="hidden h-10 w-full max-w-sm items-center gap-2 rounded-xl border border-border bg-surface-1/70 px-3 text-sm text-muted transition-colors hover:border-accent/40 hover:text-fg md:flex"
          >
            <Search className="size-4" aria-hidden />
            <span className="flex-1 text-left">{t("palette.open")}</span>
            <kbd className="rounded-md border border-border px-1.5 py-0.5 text-[11px]">⌘K</kbd>
          </button>
          <div className="flex-1" />
          <LiveIndicator />
          <LanguageSwitch />
          <ThemeToggle />
          <NotificationBell />
          <UserMenu />
        </header>
        <main className="min-h-0 flex-1 overflow-y-auto px-4 py-8 sm:px-10">
          <div className="mx-auto max-w-6xl">{children ?? <Outlet />}</div>
        </main>
        <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} pages={paletteItems} />
      </div>
    </div>
  );
}
