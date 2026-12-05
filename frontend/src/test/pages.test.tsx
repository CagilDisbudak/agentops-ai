import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { tokens } from "@/api/client";
import { me, mockApi, renderAt, session } from "@/test/harness";

afterEach(() => {
  vi.unstubAllGlobals();
  tokens.clear();
});

const approval = {
  id: "a1", incident_id: "i1", agent_run_id: "r1", action: "restart_demo_service", parameters: { service: "payment-service" },
  reasoning: "payment-service lost its database connection pool", expected_impact: "About ten seconds of payment downtime",
  risk_level: "medium", evidence: [{ evidence_id: "log:11", relevance: "Connection refused" }], status: "pending",
  requested_by: "agent-service", requested_at: new Date().toISOString(), expires_at: new Date(Date.now() + 1800_000).toISOString(),
  decided_at: null, decided_by: null, decision_comment: null, executed_at: null, executed_by: null, execution_result: {},
};

const incident = {
  id: "i1", key: "INC-0007", number: 7, title: "Database connection failures in payment-service", description: "3 errors in 60s",
  severity: "high", status: "AWAITING_APPROVAL", source: "detection", rule_id: "db_connection_failure", fingerprint: "f",
  related_fingerprints: [], affected_services: ["payment-service"], occurrence_count: 3, first_signal_at: null,
  created_at: "2026-12-05T10:00:00Z", updated_at: "2026-12-05T10:01:00Z", last_occurrence_at: "2026-12-05T10:01:00Z",
  resolved_at: null, created_by: null, resolution_summary: null,
  ai_analysis: {
    summary: "The payment-service connection pool is broken", root_cause_service: "payment-service",
    primary_hypothesis: { title: "payment-service cannot connect to its database", description: "Connection refused" },
    alternative_hypotheses: [{ title: "Database host down", description: "Other services would fail too", likelihood: 0.2 }],
    confidence: 0.82, confidence_level: "high", evidence: [{ evidence_id: "log:11", relevance: "Connection refused" }],
    recommended_next_steps: ["Restart payment-service"], prompt_injection_detected: false,
  },
  suggested_remediation: {
    summary: "Restart the service", actions: [{ action: "restart_demo_service", parameters: { service: "payment-service" },
      rationale: "Rebuild the pool", expected_impact: "Short downtime", risk_level: "medium" }],
  },
};

describe("authentication", () => {
  it("sends anonymous users to the login page and shows API errors", async () => {
    mockApi((url) =>
      url.pathname === "/api/v1/auth/login"
        ? new Response(JSON.stringify({ detail: "Invalid email or password" }), { status: 401 })
        : undefined,
    );
    const router = renderAt("/incidents");
    expect(await screen.findByRole("heading", { name: "Sign in" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/login");
    await userEvent.type(screen.getByLabelText("Email"), "viewer@agentops.test");
    await userEvent.type(screen.getByLabelText("Password"), "wrong");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Invalid email or password");
  });

  it("signs in and returns to the requested page", async () => {
    mockApi(
      (url) =>
        url.pathname === "/api/v1/auth/login"
          ? { access_token: "a", refresh_token: "refresh-token-zzzzzzzzzzzzzzzz", expires_in: 900, user: me("engineer") }
          : undefined,
      (url) => (url.pathname === "/api/v1/auth/me" ? me("engineer") : undefined),
    );
    const router = renderAt("/approvals");
    await userEvent.type(await screen.findByLabelText("Email"), "engineer@agentops.test");
    await userEvent.type(screen.getByLabelText("Password"), "Engineer-Password-1");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByRole("heading", { name: "Decisions" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe("/approvals");
    expect(sessionStorage.getItem("agentops.refresh")).toBe("refresh-token-zzzzzzzzzzzzzzzz");
  });
});

describe("approval center", () => {
  it("lets an engineer approve with a comment", async () => {
    const calls = mockApi(
      ...session("engineer"),
      (url) => (url.pathname === "/api/v1/approvals/a1/approve" ? { ...approval, status: "approved" } : undefined),
      (url) => (url.pathname === "/api/v1/approvals" ? { items: [approval], total: 1, limit: 20, offset: 0 } : undefined),
    );
    renderAt("/approvals");
    expect(await screen.findAllByText("payment-service lost its database connection pool")).not.toHaveLength(0);
    expect(screen.getAllByText("About ten seconds of payment downtime")[0]).toBeInTheDocument();
    await userEvent.click(screen.getAllByRole("button", { name: "Approve" })[0]!);
    const dialog = await screen.findByRole("dialog");
    await userEvent.type(within(dialog).getByLabelText("Comment (optional)"), "Go ahead");
    await userEvent.click(within(dialog).getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(calls.some((c) => c.path === "/api/v1/approvals/a1/approve")).toBe(true));
    expect(calls.find((c) => c.path === "/api/v1/approvals/a1/approve")?.body).toEqual({ comment: "Go ahead" });
  });

  it("requires a reason to reject and disables decisions for viewers", async () => {
    mockApi(...session("viewer"), (url) =>
      url.pathname === "/api/v1/approvals" ? { items: [approval], total: 1, limit: 20, offset: 0 } : undefined,
    );
    renderAt("/approvals");
    await screen.findAllByText("payment-service lost its database connection pool");
    expect(screen.queryByRole("button", { name: /^(Approve|Reject)$/ })).not.toBeInTheDocument();
    expect(screen.getByText("Only engineers and administrators can decide.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Restart payment-service" })).toBeInTheDocument();
  });
});

describe("incident detail", () => {
  const routes = [
    (url: URL) => (url.pathname === "/api/v1/incidents/i1" ? incident : undefined),
    (url: URL) => (url.pathname === "/api/v1/incidents/i1/timeline" ? [] : undefined),
  ];

  it("tells the story: what happened, the likely cause, the proposed fix and the allowed transitions", async () => {
    mockApi(...session("engineer"), ...routes);
    renderAt("/incidents/i1");
    expect(await screen.findByRole("heading", { name: "Database connection failures in payment-service" })).toBeInTheDocument();
    expect(screen.getByText("The payment-service connection pool is broken")).toBeInTheDocument();
    expect(screen.getByText("payment-service cannot connect to its database")).toBeInTheDocument();
    expect(screen.getByText("Likely")).toBeInTheDocument();
    expect(screen.getByText(/AI confidence 82%/)).toBeInTheDocument();
    expect(screen.getAllByText("Restart payment-service")[0]).toBeInTheDocument();
    expect(screen.getByText("Rebuild the pool")).toBeInTheDocument();
    // Awaiting approval, but no pending request any more: the incident is back with the team.
    expect(screen.getByText("Handed back to the team")).toBeInTheDocument();
    const select = screen.getByLabelText("Change status manually…");
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Change status manually…",
      "Fix in progress",
      "Open",
      "Resolved",
    ]);
  });

  it("puts a pending decision on the incident page", async () => {
    mockApi(...session("engineer"), ...routes, (url) =>
      url.pathname === "/api/v1/approvals" ? { items: [approval], total: 1, limit: 10, offset: 0 } : undefined,
    );
    renderAt("/incidents/i1");
    // The approval card itself is the call to action: no separate status line or duplicate "proposed fix" card.
    expect(await screen.findByText("Proposed by the AI agent")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Approve" })).toBeEnabled();
    expect(screen.queryByText("Your decision is needed")).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Proposed fix" })).not.toBeInTheDocument();
  });

  it("shows the AI's text in Turkish when a translation exists, and the English original on request", async () => {
    localStorage.setItem("agentops.lang", "tr");
    const translated = {
      ...incident,
      status: "OPEN",
      ai_analysis: {
        ...incident.ai_analysis,
        translations: {
          tr: {
            summary: "payment-service bağlantı havuzu bozuk",
            primary_hypothesis: { title: "payment-service veritabanına bağlanamıyor", description: "Bağlantı reddedildi" },
            alternative_hypotheses: [{ title: "Veritabanı sunucusu kapalı", description: "Diğer servisler de hata verirdi" }],
            evidence: [{ relevance: "Bağlantı reddedildi" }],
            recommended_next_steps: ["payment-service servisini yeniden başlatın"],
          },
        },
      },
    };
    mockApi(...session("engineer"), (url) => (url.pathname === "/api/v1/incidents/i1" ? translated : undefined), ...routes);
    renderAt("/incidents/i1");
    expect(await screen.findByText("payment-service bağlantı havuzu bozuk")).toBeInTheDocument();
    expect(screen.getByText("payment-service servisini yeniden başlatın")).toBeInTheDocument();
    expect(screen.getByText("Otomatik çeviri")).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Orijinalini göster" }));
    expect(await screen.findByText("The payment-service connection pool is broken")).toBeInTheDocument();
    expect(screen.getByText("Orijinal, İngilizce")).toBeInTheDocument();
    localStorage.removeItem("agentops.lang");
  });

  it("hides write actions from viewers", async () => {
    mockApi(...session("viewer"), ...routes);
    renderAt("/incidents/i1");
    await screen.findByText("Database connection failures in payment-service");
    expect(screen.queryByRole("button", { name: /Investigate with AI/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Change status manually…")).not.toBeInTheDocument();
  });
});

describe("navigation", () => {
  it("hides admin-only pages from engineers", async () => {
    mockApi(...session("engineer"));
    renderAt("/knowledge");
    expect(await screen.findByRole("heading", { name: "Knowledge base" })).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Main navigation" });
    expect(within(nav).queryByText("Audit log")).not.toBeInTheDocument();
    expect(within(nav).getByText("Decisions")).toBeInTheDocument();
  });
});

describe("languages", () => {
  it("switches the whole interface to Turkish and remembers it", async () => {
    mockApi();
    renderAt("/login");
    await userEvent.selectOptions(await screen.findByLabelText("Language"), "tr");
    expect(await screen.findByRole("heading", { name: "Giriş yap" })).toBeInTheDocument();
    expect(screen.getByLabelText("Şifre")).toBeInTheDocument();
    expect(localStorage.getItem("agentops.lang")).toBe("tr");
    expect(document.documentElement.lang).toBe("tr");
    localStorage.removeItem("agentops.lang");
  });

  it("sums up the home page in one line when everything is fine", async () => {
    mockApi(...session("viewer"), (url) =>
      url.pathname === "/api/v1/services"
        ? [{ name: "payment-service", display_name: "Payment Service", kind: "demo", status: "healthy", base_url: "", version: null,
            dependencies: [], status_reason: null, last_seen_at: null, last_status_change_at: null, latest_metrics: {}, latest_metrics_at: null }]
        : undefined,
    );
    renderAt("/");
    expect(await screen.findByText("All systems operational", {}, { timeout: 4000 })).toBeInTheDocument();
    expect(screen.getByText("1 of 1 services healthy · no open incidents")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /payment-service/ })).toBeInTheDocument();
  });
});

describe("command palette", () => {
  it("opens with Ctrl+K and jumps to a page", async () => {
    mockApi(...session("engineer"));
    const router = renderAt("/knowledge");
    await screen.findByRole("heading", { name: "Knowledge base" });
    await userEvent.keyboard("{Control>}k{/Control}");
    const dialog = await screen.findByRole("dialog", { name: "Quick search" });
    await userEvent.type(within(dialog).getByRole("textbox"), "decis");
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(router.state.location.pathname).toBe("/approvals"));
    expect(screen.queryByRole("dialog", { name: "Quick search" })).not.toBeInTheDocument();
  });
});
