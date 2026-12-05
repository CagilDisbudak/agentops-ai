import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { vi } from "vitest";

import { routes } from "@/App";
import { AuthProvider } from "@/auth/AuthContext";
import { I18nProvider } from "@/i18n";
import { ThemeProvider } from "@/theme";

export type Route = (url: URL, init: RequestInit) => unknown | Response | undefined;

export const PERMISSIONS: Record<string, string[]> = {
  viewer: ["incidents:read", "logs:read", "services:read", "metrics:read", "agent:read", "knowledge:read", "mcp:read"],
  engineer: [
    "incidents:read", "logs:read", "services:read", "metrics:read", "agent:read", "knowledge:read", "mcp:read",
    "incidents:write", "approvals:decide", "agent:run", "knowledge:write", "demo:faults",
  ],
  admin: [
    "incidents:read", "logs:read", "services:read", "metrics:read", "agent:read", "knowledge:read", "mcp:read",
    "incidents:write", "approvals:decide", "agent:run", "knowledge:write", "demo:faults",
    "audit:read", "settings:write", "users:manage", "rules:write",
  ],
};

export type TestRole = "viewer" | "engineer" | "admin";

export function me(role: TestRole) {
  return {
    id: "00000000-0000-0000-0000-000000000001", email: `${role}@agentops.test`, full_name: role, role,
    is_active: true, last_login_at: null, created_at: "2026-12-01T00:00:00Z", permissions: PERMISSIONS[role],
  };
}

function respond(value: unknown): Response {
  if (value instanceof Response) return value;
  return new Response(JSON.stringify(value), { status: 200, headers: { "Content-Type": "application/json" } });
}

/** fetch stub: the first route returning a value answers; unknown calls return an empty page. */
export function mockApi(...handlers: Route[]) {
  const calls: { method: string; path: string; body: unknown }[] = [];
  const fetchMock = vi.fn(async (input: string, init: RequestInit = {}) => {
    const url = new URL(input, "http://localhost");
    calls.push({ method: init.method ?? "GET", path: url.pathname, body: init.body ? JSON.parse(String(init.body)) : undefined });
    for (const handler of handlers) {
      const value = handler(url, init);
      if (value !== undefined) return respond(value);
    }
    return respond({ items: [], total: 0, limit: 50, offset: 0, unread: 0 });
  });
  vi.stubGlobal("fetch", fetchMock);
  return calls;
}

export function session(role: TestRole): Route[] {
  sessionStorage.setItem("agentops.refresh", "refresh-token-xxxxxxxxxxxxxxxx");
  return [
    (url) =>
      url.pathname === "/api/v1/auth/refresh"
        ? { access_token: `access-${role}`, refresh_token: "refresh-token-yyyyyyyyyyyyyyyy", expires_in: 900, user: me(role) }
        : undefined,
    (url) => (url.pathname === "/api/v1/auth/me" ? me(role) : undefined),
  ];
}

export function renderAt(path: string) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const router = createMemoryRouter(routes, { initialEntries: [path] });
  render(
    <I18nProvider>
      <ThemeProvider>
        <QueryClientProvider client={queryClient}>
          <AuthProvider>
            <RouterProvider router={router} />
          </AuthProvider>
        </QueryClientProvider>
      </ThemeProvider>
    </I18nProvider>,
  );
  return router;
}
