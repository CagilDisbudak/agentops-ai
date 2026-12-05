// HTTP client for the gateway: bearer auth, single-flight token refresh on 401, problem+json errors.
//
// The access token (15 min) lives in memory only. The refresh token is kept in sessionStorage so a reload keeps the
// session while closing the tab ends it; the gateway's CSP limits what injected script could do with it.

import type { TokenResponse } from "./types";

const REFRESH_KEY = "agentops.refresh";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string | undefined;
  readonly correlationId: string | undefined;

  constructor(status: number, message: string, code?: string, correlationId?: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
    this.correlationId = correlationId;
  }
}

type Listener = (token: string | null) => void;

class TokenStore {
  private access: string | null = null;
  private listeners = new Set<Listener>();

  get accessToken(): string | null {
    return this.access;
  }

  get refreshToken(): string | null {
    return sessionStorage.getItem(REFRESH_KEY);
  }

  set(tokens: Pick<TokenResponse, "access_token" | "refresh_token">): void {
    this.access = tokens.access_token;
    sessionStorage.setItem(REFRESH_KEY, tokens.refresh_token);
    this.listeners.forEach((l) => l(this.access));
  }

  clear(): void {
    this.access = null;
    sessionStorage.removeItem(REFRESH_KEY);
    this.listeners.forEach((l) => l(null));
  }

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  }
}

export const tokens = new TokenStore();

async function toError(response: Response): Promise<ApiError> {
  let detail = `${response.status} ${response.statusText || "Request failed"}`;
  let code: string | undefined;
  let correlationId: string | undefined;
  try {
    const body = (await response.json()) as Record<string, unknown>;
    if (typeof body.detail === "string") detail = body.detail;
    else if (Array.isArray(body.detail)) {
      // FastAPI request validation: [{loc, msg}]
      detail = body.detail
        .map((d: { loc?: unknown[]; msg?: string }) => `${(d.loc ?? []).slice(1).join(".")}: ${d.msg ?? ""}`)
        .join("; ");
    }
    if (typeof body.code === "string") code = body.code;
    if (typeof body.correlation_id === "string") correlationId = body.correlation_id;
  } catch {
    // non-JSON error body: keep the status line
  }
  return new ApiError(response.status, detail, code, correlationId);
}

let refreshing: Promise<boolean> | null = null;
let onSessionExpired: (() => void) | null = null;

export function setSessionExpiredHandler(handler: () => void): void {
  onSessionExpired = handler;
}

/** Rotate the refresh token once, even if many requests hit 401 at the same time. */
export function refreshSession(): Promise<boolean> {
  if (!refreshing) {
    refreshing = (async () => {
      const refresh = tokens.refreshToken;
      if (!refresh) return false;
      const response = await fetch("/api/v1/auth/refresh", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ refresh_token: refresh }),
      });
      if (!response.ok) {
        tokens.clear();
        return false;
      }
      tokens.set((await response.json()) as TokenResponse);
      return true;
    })().finally(() => {
      refreshing = null;
    });
  }
  return refreshing;
}

export interface RequestOptions {
  method?: string;
  query?: Record<string, string | number | boolean | string[] | null | undefined>;
  body?: unknown;
  form?: FormData;
  signal?: AbortSignal;
  /** Return the raw response (downloads). */
  raw?: boolean;
}

function buildUrl(path: string, query?: RequestOptions["query"]): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query ?? {})) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) value.forEach((v) => params.append(key, v));
    else params.append(key, String(value));
  }
  const qs = params.toString();
  return qs ? `${path}?${qs}` : path;
}

export async function request<T>(path: string, options: RequestOptions = {}, retried = false): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  if (tokens.accessToken) headers.Authorization = `Bearer ${tokens.accessToken}`;
  let body: BodyInit | undefined;
  if (options.form) body = options.form;
  else if (options.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }
  const response = await fetch(buildUrl(path, options.query), {
    method: options.method ?? (body ? "POST" : "GET"),
    headers,
    body,
    signal: options.signal,
  });
  if (response.status === 401 && !retried && !path.startsWith("/api/v1/auth/")) {
    if (await refreshSession()) return request<T>(path, options, true);
    onSessionExpired?.();
  }
  if (!response.ok) throw await toError(response);
  if (options.raw) return response as T;
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export const api = {
  get: <T>(path: string, query?: RequestOptions["query"], signal?: AbortSignal) =>
    request<T>(path, { query, signal }),
  post: <T>(path: string, body?: unknown) => request<T>(path, { method: "POST", body }),
  put: <T>(path: string, body?: unknown) => request<T>(path, { method: "PUT", body }),
  patch: <T>(path: string, body?: unknown) => request<T>(path, { method: "PATCH", body }),
  del: <T>(path: string) => request<T>(path, { method: "DELETE" }),
  upload: <T>(path: string, form: FormData, method = "POST") => request<T>(path, { method, form }),
};

/** Download a file through the authenticated client (e.g. report exports). */
export async function download(path: string, query: RequestOptions["query"], filename: string): Promise<void> {
  const response = await request<Response>(path, { query, raw: true });
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}
