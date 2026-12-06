import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Bell,
  BookOpen,
  Bot,
  CheckCheck,
  ChevronDown,
  ClipboardCheck,
  LayoutDashboard,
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
  X,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router";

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
import { notificationText } from "@/lib/notifications";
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

interface NavGroup {
  section: MessageKey;
  /** Short label of the group's menu in the top bar; groups without one are shown as plain links. */
  menu?: MessageKey;
  items: NavItem[];
}

const NAV: NavGroup[] = [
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
    menu: "nav.menu.ai",
    items: [
      { to: "/agent", label: "nav.agent", hint: "nav.agent.hint", icon: Bot },
      { to: "/knowledge", label: "nav.knowledge", hint: "nav.knowledge.hint", icon: BookOpen },
      { to: "/mcp", label: "nav.tools", hint: "nav.tools.hint", icon: Wrench },
    ],
  },
  {
    section: "nav.section.admin",
    menu: "nav.menu.admin",
    items: [
      { to: "/audit", label: "nav.audit", hint: "nav.audit.hint", icon: ShieldCheck, permission: P.auditRead },
      { to: "/settings", label: "nav.settings", hint: "nav.settings.hint", icon: Settings },
    ],
  },
];

/** The product mark: a light tile with a pulse line. */
export function Logo({ className }: { className?: string }) {
  return (
    <span className={cn("flex size-[30px] items-center justify-center rounded-[9px] bg-primary text-primary-fg", className)} aria-hidden>
      <Activity className="size-[18px]" strokeWidth={2.4} />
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

function useVisibleNav(): NavGroup[] {
  const { can } = useAuth();
  return NAV.map((group) => ({ ...group, items: group.items.filter((item) => !item.permission || can(item.permission)) })).filter(
    (group) => group.items.length > 0,
  );
}

function PendingBadge({ n }: { n: number }) {
  const t = useT();
  if (n <= 0) return null;
  return (
    <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-warn px-1.5 text-[11px] font-bold tabular-nums text-primary-fg">
      <span aria-hidden>{n}</span>
      <span className="sr-only">{n === 1 ? t("nav.pendingBadge.one") : t("nav.pendingBadge", { n })}</span>
    </span>
  );
}

const pill = (active: boolean) =>
  cn(
    "inline-flex h-9 items-center gap-1.5 whitespace-nowrap rounded-lg px-3 text-[13px] transition-colors",
    active ? "bg-surface-2 font-medium text-fg" : "text-muted hover:bg-surface-2/70 hover:text-fg",
  );

/** A group of pages behind one button in the top bar (AI, administration). */
function NavMenu({ label, items }: { label: string; items: NavItem[] }) {
  const t = useT();
  const location = useLocation();
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const active = items.some((item) => location.pathname === item.to || location.pathname.startsWith(`${item.to}/`));
  useEffect(() => setOpen(false), [location.pathname]);
  useEffect(() => {
    if (!open) return;
    const onClick = (e: MouseEvent) => {
      if (!ref.current?.contains(e.target as Node)) setOpen(false);
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setOpen(false);
    };
    document.addEventListener("mousedown", onClick);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onClick);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);
  return (
    <div className="relative" ref={ref}>
      <button type="button" className={pill(active)} aria-expanded={open} aria-haspopup="true" onClick={() => setOpen((v) => !v)}>
        {label}
        <ChevronDown className={cn("size-3.5 transition-transform", open && "rotate-180")} aria-hidden />
      </button>
      {open && (
        <div className="absolute left-0 top-full z-40 mt-2 w-80 rounded-2xl border border-border-strong bg-surface-1 p-1.5 shadow-2xl shadow-black/40">
          {items.map((item) => (
            <NavLink
              key={item.to}
              to={item.to}
              className={({ isActive }) => cn("flex items-start gap-3 rounded-xl px-3 py-2.5 transition-colors", isActive ? "bg-surface-2" : "hover:bg-surface-2")}
            >
              <item.icon className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden />
              <span className="min-w-0">
                <span className="block text-[13px] font-medium text-fg">{t(item.label)}</span>
                <span className="block text-xs leading-snug text-muted">{t(item.hint)}</span>
              </span>
            </NavLink>
          ))}
        </div>
      )}
    </div>
  );
}

function TopNav() {
  const t = useT();
  const groups = useVisibleNav();
  const pending = usePendingApprovals();
  return (
    <nav className="hidden items-center gap-0.5 lg:flex" aria-label={t("nav.main")}>
      {groups.flatMap((group) =>
        group.menu
          ? [<NavMenu key={group.section} label={t(group.menu)} items={group.items} />]
          : group.items.map((item) => (
              <NavLink key={item.to} to={item.to} end={item.to === "/"} title={t(item.hint)} className={({ isActive }) => pill(isActive)}>
                {t(item.label)}
                {item.badge === "pendingApprovals" && <PendingBadge n={pending} />}
              </NavLink>
            )),
      )}
    </nav>
  );
}

/** The full menu in a drawer, for screens too narrow for the top bar. */
function MobileNav({ onClose }: { onClose: () => void }) {
  const t = useT();
  const groups = useVisibleNav();
  const pending = usePendingApprovals();
  return (
    <div className="fixed inset-0 z-40 lg:hidden">
      <div className="absolute inset-0 bg-black/60" onClick={onClose} />
      <nav className="absolute inset-y-0 left-0 flex w-72 flex-col gap-5 overflow-y-auto border-r border-border bg-surface-0 px-3 pb-6" aria-label={t("nav.main")}>
        <div className="flex h-16 shrink-0 items-center justify-between px-2">
          <Link to="/" className="flex items-center gap-2.5" onClick={onClose} aria-label="AgentOps">
            <Logo />
            <span className="font-display text-[17px] font-semibold tracking-tight">AgentOps</span>
          </Link>
          <button className="flex size-10 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-fg" onClick={onClose} aria-label={t("common.close")}>
            <X className="size-4" />
          </button>
        </div>
        {groups.map((group) => (
          <div key={group.section} className="space-y-0.5">
            <p className="px-2 pb-1 font-mono text-[11px] uppercase tracking-[0.14em] text-muted">{t(group.section)}</p>
            {group.items.map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                onClick={onClose}
                className={({ isActive }) =>
                  cn("flex h-11 items-center gap-3 rounded-xl px-3 text-sm transition-colors", isActive ? "bg-surface-2 font-medium text-fg" : "text-fg/80 hover:bg-surface-2 hover:text-fg")
                }
              >
                <item.icon className="size-4 text-muted" aria-hidden />
                <span className="flex-1">{t(item.label)}</span>
                {item.badge === "pendingApprovals" && <PendingBadge n={pending} />}
              </NavLink>
            ))}
          </div>
        ))}
      </nav>
    </div>
  );
}

function LanguageSwitch() {
  const { language, setLanguage, t } = useI18n();
  return (
    <label className="flex h-9 items-center rounded-lg px-2 text-muted hover:bg-surface-2">
      <span className="sr-only">{t("header.language")}</span>
      <select
        value={language}
        onChange={(e) => setLanguage(e.target.value as typeof language)}
        className="cursor-pointer bg-transparent text-[13px] text-fg focus:outline-none"
        aria-label={t("header.language")}
      >
        {LANGUAGES.map((l) => (
          <option key={l.value} value={l.value} className="bg-surface-1 text-fg">{l.label}</option>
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
    <button onClick={toggle} className="flex size-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-fg" aria-label={label} title={label}>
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
    <span className="mr-1 hidden items-center gap-2 font-mono text-[11px] uppercase tracking-[0.12em] text-muted xl:flex" title={t("header.liveHint")}>
      <Dot tone={tone} className={cn(state === "open" && "ao-ping text-ok")} />
      {label}
    </span>
  );
}

function NotificationBell() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
  const { t, language } = useI18n();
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
        className={cn("relative flex size-9 items-center justify-center rounded-lg hover:bg-surface-2 hover:text-fg", unread > 0 ? "text-fg" : "text-muted")}
        aria-label={t("header.notifications", { n: unread })}
      >
        <Bell className="size-4" />
        {unread > 0 && <span className="absolute right-2 top-2 size-2 rounded-full border-2 border-surface-0 bg-bad" aria-hidden />}
      </button>
      {open && (
        <div className="absolute right-0 z-40 mt-2 w-96 max-w-[calc(100vw-2rem)] overflow-hidden rounded-2xl border border-border-strong bg-surface-1 shadow-2xl shadow-black/40">
          <div className="flex items-center justify-between border-b border-border px-4 py-3">
            <span className="font-display text-sm font-semibold">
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
                    <span className={cn("block truncate text-[13px]", n.read ? "text-muted" : "font-medium text-fg")}>{notificationText(n, t, language).title}</span>
                    <span className="line-clamp-2 block text-xs text-muted">{notificationText(n, t, language).body}</span>
                  </span>
                  <span className="shrink-0 pt-0.5 font-mono text-[11px] text-muted">{timeAgo(n.created_at)}</span>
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
    <div className="ml-1 flex items-center gap-1">
      <span
        className="flex size-8 items-center justify-center rounded-full border border-border-strong bg-surface-2 text-[11px] font-semibold text-fg"
        title={`${user.full_name || user.email} · ${t(`role.${user.role}` as MessageKey)}`}
        aria-hidden
      >
        {initials(user.full_name || user.email)}
      </span>
      <span className="hidden px-1.5 text-[13px] text-fg 2xl:inline">{user.full_name || user.email}</span>
      <button onClick={() => void logout()} className="flex size-9 items-center justify-center rounded-lg text-muted hover:bg-surface-2 hover:text-fg" aria-label={t("header.signOut")} title={t("header.signOut")}>
        <LogOut className="size-4" />
      </button>
    </div>
  );
}

function usePaletteItems(): PaletteItem[] {
  const t = useT();
  return useVisibleNav().flatMap((group) => group.items.map((item) => ({ id: item.to, label: t(item.label), hint: t(item.hint), icon: item.icon, to: item.to })));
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
    <div className="flex h-full flex-col">
      <header className="z-30 shrink-0 border-b border-border bg-surface-0">
        <div className="mx-auto flex h-16 max-w-[1360px] items-center gap-1 px-4 sm:px-8 lg:px-10">
          <button className="-ml-2 flex size-10 items-center justify-center rounded-lg text-muted hover:text-fg lg:hidden" onClick={() => setMobileOpen(true)} aria-label={t("header.openMenu")}>
            <Menu className="size-5" />
          </button>
          <Link to="/" className="mr-4 flex shrink-0 items-center gap-2.5" aria-label="AgentOps">
            <Logo />
            <span className="font-display text-[17px] font-semibold tracking-tight">AgentOps</span>
          </Link>
          <TopNav />
          <div className="flex-1" />
          <button
            onClick={() => setPaletteOpen(true)}
            className="hidden h-9 items-center gap-2 rounded-lg border border-border bg-surface-1 px-3 text-[13px] text-muted transition-colors hover:border-border-strong hover:text-fg md:flex"
            aria-label={t("palette.open")}
          >
            <Search className="size-4" aria-hidden />
            <span className="hidden xl:inline">{t("palette.short")}</span>
            <kbd className="hidden rounded-md border border-border-strong px-1.5 font-mono text-[11px] text-muted xl:inline">⌘K</kbd>
          </button>
          <LiveIndicator />
          <LanguageSwitch />
          <ThemeToggle />
          <NotificationBell />
          <UserMenu />
        </div>
      </header>
      {mobileOpen && <MobileNav onClose={() => setMobileOpen(false)} />}
      <main className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden">
        <div className="mx-auto max-w-[1360px] px-4 pb-16 pt-6 sm:px-8 lg:px-10 lg:pt-8">{children ?? <Outlet />}</div>
      </main>
      <CommandPalette open={paletteOpen} onClose={() => setPaletteOpen(false)} pages={paletteItems} />
    </div>
  );
}
