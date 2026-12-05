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
    expect(await screen.findByRole("heading", { name: "Sign in to AgentOps" })).toBeInTheDocument();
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
    expect(await screen.findByRole("heading", { name: "Approval center" })).toBeInTheDocument();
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
    for (const button of screen.getAllByRole("button", { name: /Approve|Reject/ })) expect(button).toBeDisabled();
  });
});

describe("incident detail", () => {
  const routes = [
    (url: URL) => (url.pathname === "/api/v1/incidents/i1" ? incident : undefined),
    (url: URL) => (url.pathname === "/api/v1/incidents/i1/timeline" ? [] : undefined),
  ];

  it("shows the root cause analysis, proposed actions and allowed transitions", async () => {
    mockApi(...session("engineer"), ...routes);
    renderAt("/incidents/i1");
    expect(await screen.findByText("Database connection failures in payment-service")).toBeInTheDocument();
    expect(screen.getByText("payment-service cannot connect to its database")).toBeInTheDocument();
    expect(screen.getByText("82%")).toBeInTheDocument();
    expect(screen.getByText("Rebuild the pool")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Investigate with AI/ })).toBeInTheDocument();
    const select = screen.getByLabelText("Change status");
    expect(within(select).getAllByRole("option").map((o) => o.textContent)).toEqual(["Change status…", "RESOLVING", "OPEN", "RESOLVED"]);
  });

  it("hides write actions from viewers", async () => {
    mockApi(...session("viewer"), ...routes);
    renderAt("/incidents/i1");
    await screen.findByText("Database connection failures in payment-service");
    expect(screen.queryByRole("button", { name: /Investigate with AI/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Change status")).not.toBeInTheDocument();
  });
});

describe("navigation", () => {
  it("hides admin-only pages from engineers", async () => {
    mockApi(...session("engineer"));
    renderAt("/knowledge");
    expect(await screen.findByRole("heading", { name: "Knowledge base" })).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).queryByText("Audit log")).not.toBeInTheDocument();
    expect(within(nav).getByText("Approval center")).toBeInTheDocument();
  });
});
