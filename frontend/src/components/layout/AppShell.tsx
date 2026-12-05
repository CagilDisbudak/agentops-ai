import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  Bell,
  BookOpen,
  Bot,
  CheckCheck,
  ClipboardCheck,
  LayoutDashboard,
  LogOut,
  type LucideIcon,
  Menu,
  ScrollText,
  Server,
  Settings,
  ShieldCheck,
  Siren,
  Wrench,
} from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { Link, NavLink, Outlet, useNavigate } from "react-router";

import { keys, notifications as notificationsApi } from "@/api/endpoints";
import type { Notification } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import { Badge, Dot } from "@/components/ui";
import { severityTone } from "@/components/badges";
import { socket } from "@/hooks/socket";
import { useChannel, useSocketState } from "@/hooks/useLive";
import { cn } from "@/lib/cn";
import { timeAgo } from "@/lib/format";
import { P } from "@/lib/permissions";

interface NavItem {
  to: string;
  label: string;
  icon: LucideIcon;
  permission?: string;
}

const NAV: { section: string; items: NavItem[] }[] = [
  {
    section: "Observe",
    items: [
      { to: "/", label: "Overview", icon: LayoutDashboard },
      { to: "/logs", label: "Live logs", icon: ScrollText },
      { to: "/services", label: "Services", icon: Server },
    ],
  },
  {
    section: "Respond",
    items: [
      { to: "/incidents", label: "Incidents", icon: Siren },
      { to: "/approvals", label: "Approval center", icon: ClipboardCheck },
      { to: "/agent", label: "Agent runs", icon: Bot },
    ],
  },
  {
    section: "Platform",
    items: [
      { to: "/knowledge", label: "Knowledge base", icon: BookOpen },
      { to: "/mcp", label: "MCP tools", icon: Wrench },
      { to: "/audit", label: "Audit log", icon: ShieldCheck, permission: P.auditRead },
      { to: "/settings", label: "Settings", icon: Settings },
    ],
  },
];

function Sidebar({ onNavigate }: { onNavigate?: () => void }) {
  const { can } = useAuth();
  return (
    <nav className="flex h-full flex-col gap-6 px-3 py-5" aria-label="Main">
      <Link to="/" className="flex items-center gap-2 px-2" onClick={onNavigate}>
        <span className="flex size-8 items-center justify-center rounded-lg bg-accent/15 text-accent">
          <Activity className="size-4" />
        </span>
        <span className="text-sm font-semibold tracking-tight">AgentOps</span>
      </Link>
      {NAV.map((group) => (
        <div key={group.section} className="space-y-1">
          <p className="px-2 text-[10px] font-semibold uppercase tracking-widest text-muted/70">{group.section}</p>
          {group.items
            .filter((item) => !item.permission || can(item.permission))
            .map((item) => (
              <NavLink
                key={item.to}
                to={item.to}
                end={item.to === "/"}
                onClick={onNavigate}
                className={({ isActive }) =>
                  cn(
                    "flex items-center gap-2.5 rounded-md px-2 py-1.5 text-sm transition-colors",
                    isActive ? "bg-surface-3 text-fg" : "text-muted hover:bg-surface-2 hover:text-fg",
                  )
                }
              >
                <item.icon className="size-4" aria-hidden />
                {item.label}
              </NavLink>
            ))}
        </div>
      ))}
    </nav>
  );
}

function LiveIndicator() {
  const state = useSocketState();
  const tone = state === "open" ? "ok" : state === "connecting" ? "warn" : "bad";
  const label = state === "open" ? "Live" : state === "connecting" ? "Connecting" : "Offline";
  return (
    <span className="hidden items-center gap-1.5 text-xs text-muted sm:flex" title={`Real-time updates: ${label}`}>
      <Dot tone={tone} />
      {label}
    </span>
  );
}

function NotificationBell() {
  const queryClient = useQueryClient();
  const navigate = useNavigate();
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
        className="relative rounded-md p-2 text-muted hover:bg-surface-2 hover:text-fg"
        aria-label={`Notifications (${unread} unread)`}
      >
        <Bell className="size-4" />
        {unread > 0 && (
          <span className="absolute -right-0.5 -top-0.5 flex min-w-4 items-center justify-center rounded-full bg-bad px-1 text-[10px] font-semibold text-white">
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 z-40 mt-2 w-96 max-w-[calc(100vw-2rem)] overflow-hidden rounded-xl border border-border bg-surface-1 shadow-2xl">
          <div className="flex items-center justify-between border-b border-border px-4 py-2.5">
            <span className="text-sm font-semibold">Notifications</span>
            <button
              className="flex items-center gap-1 text-xs text-muted hover:text-fg disabled:opacity-40"
              disabled={unread === 0 || markAll.isPending}
              onClick={() => markAll.mutate()}
            >
              <CheckCheck className="size-3.5" /> Mark all read
            </button>
          </div>
          <ul className="max-h-96 overflow-y-auto">
            {inbox.data?.items.length === 0 && <li className="px-4 py-8 text-center text-xs text-muted">No notifications yet.</li>}
            {inbox.error && <li className="px-4 py-6 text-center text-xs text-bad">Notifications are unavailable.</li>}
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
  if (!user) return null;
  return (
    <div className="flex items-center gap-3">
      <div className="hidden text-right sm:block">
        <div className="text-xs font-medium text-fg">{user.full_name || user.email}</div>
        <div className="text-[11px] text-muted">{user.email}</div>
      </div>
      <Badge tone={user.role === "admin" ? "accent" : user.role === "engineer" ? "info" : "neutral"}>{user.role}</Badge>
      <button onClick={() => void logout()} className="rounded-md p-2 text-muted hover:bg-surface-2 hover:text-fg" aria-label="Sign out">
        <LogOut className="size-4" />
      </button>
    </div>
  );
}

export function AppShell({ children }: { children?: ReactNode }) {
  const [mobileOpen, setMobileOpen] = useState(false);
  useEffect(() => {
    socket.start();
    return () => socket.stop();
  }, []);
  return (
    <div className="flex h-full">
      <aside className="hidden w-60 shrink-0 border-r border-border bg-surface-1 lg:block">
        <Sidebar />
      </aside>
      {mobileOpen && (
        <div className="fixed inset-0 z-40 lg:hidden">
          <div className="absolute inset-0 bg-black/60" onClick={() => setMobileOpen(false)} />
          <aside className="absolute inset-y-0 left-0 w-64 border-r border-border bg-surface-1">
            <Sidebar onNavigate={() => setMobileOpen(false)} />
          </aside>
        </div>
      )}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex h-14 shrink-0 items-center justify-between gap-3 border-b border-border bg-surface-1/60 px-4 backdrop-blur">
          <button className="rounded-md p-2 text-muted hover:text-fg lg:hidden" onClick={() => setMobileOpen(true)} aria-label="Open menu">
            <Menu className="size-5" />
          </button>
          <div className="flex-1" />
          <LiveIndicator />
          <NotificationBell />
          <UserMenu />
        </header>
        <main className="min-h-0 flex-1 overflow-y-auto px-4 py-6 sm:px-8">
          <div className="mx-auto max-w-7xl">{children ?? <Outlet />}</div>
        </main>
      </div>
    </div>
  );
}
