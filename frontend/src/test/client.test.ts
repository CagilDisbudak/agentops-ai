import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { api, ApiError, refreshSession, setSessionExpiredHandler, tokens } from "@/api/client";

function json(status: number, body: unknown) {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "Content-Type": status >= 400 ? "application/problem+json" : "application/json" },
  });
}

describe("api client", () => {
  const fetchMock = vi.fn();
  beforeEach(() => {
    vi.stubGlobal("fetch", fetchMock);
    tokens.set({ access_token: "old-access", refresh_token: "refresh-1-xxxxxxxxxxxxxxxxxxxx" });
  });
  afterEach(() => {
    fetchMock.mockReset();
    vi.unstubAllGlobals();
    tokens.clear();
  });

  it("sends the bearer token and query parameters", async () => {
    fetchMock.mockResolvedValueOnce(json(200, { ok: true }));
    await api.get("/api/v1/logs", { level: ["ERROR", "CRITICAL"], q: "db", cursor: null, empty: "" });
    const [url, init] = fetchMock.mock.calls[0]!;
    expect(url).toBe("/api/v1/logs?level=ERROR&level=CRITICAL&q=db");
    expect((init as RequestInit).headers).toMatchObject({ Authorization: "Bearer old-access" });
  });

  it("refreshes once on 401 and retries, even for concurrent requests", async () => {
    fetchMock.mockImplementation(async (url: string, init: RequestInit) => {
      if (url === "/api/v1/auth/refresh") {
        await new Promise((r) => setTimeout(r, 5));
        return json(200, { access_token: "new-access", refresh_token: "refresh-2-xxxxxxxxxxxxxxxxxxxx", expires_in: 900 });
      }
      const auth = (init.headers as Record<string, string>).Authorization;
      return auth === "Bearer new-access" ? json(200, { url }) : json(401, { detail: "expired" });
    });
    const [a, b] = await Promise.all([api.get<{ url: string }>("/api/v1/a"), api.get<{ url: string }>("/api/v1/b")]);
    expect([a.url, b.url]).toEqual(["/api/v1/a", "/api/v1/b"]);
    expect(fetchMock.mock.calls.filter(([u]) => u === "/api/v1/auth/refresh")).toHaveLength(1);
    expect(tokens.accessToken).toBe("new-access");
    expect(sessionStorage.getItem("agentops.refresh")).toBe("refresh-2-xxxxxxxxxxxxxxxxxxxx");
  });

  it("ends the session when the refresh token is rejected", async () => {
    const expired = vi.fn();
    setSessionExpiredHandler(expired);
    fetchMock.mockImplementation(async (url: string) =>
      url === "/api/v1/auth/refresh" ? json(401, { detail: "reused" }) : json(401, { detail: "expired" }),
    );
    await expect(api.get("/api/v1/incidents")).rejects.toBeInstanceOf(ApiError);
    expect(expired).toHaveBeenCalledOnce();
    expect(tokens.accessToken).toBeNull();
    expect(await refreshSession()).toBe(false); // nothing left to refresh with
  });

  it("turns problem+json into readable errors", async () => {
    fetchMock.mockResolvedValueOnce(json(409, { detail: "Approval is executed", code: "conflict", correlation_id: "abc" }));
    const error = await api.post("/api/v1/approvals/1/approve").catch((e: unknown) => e);
    expect(error).toMatchObject({ status: 409, message: "Approval is executed", code: "conflict", correlationId: "abc" });

    fetchMock.mockResolvedValueOnce(json(422, { detail: [{ loc: ["body", "title"], msg: "too short" }] }));
    await expect(api.post("/api/v1/incidents", {})).rejects.toThrow("title: too short");
  });

  it("returns undefined for 204 responses", async () => {
    fetchMock.mockResolvedValueOnce(new Response(null, { status: 204 }));
    await expect(api.post("/api/v1/notifications/1/read")).resolves.toBeUndefined();
  });
});
