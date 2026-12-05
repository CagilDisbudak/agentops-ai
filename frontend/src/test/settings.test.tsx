import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";

import { tokens } from "@/api/client";
import { mockApi, renderAt, session } from "@/test/harness";

afterEach(() => {
  vi.unstubAllGlobals();
  tokens.clear();
});

const settings = {
  provider: "mock", model: "agentops-deterministic-v1", base_url: null, api_key_configured: false,
  structured_method: "function_calling", temperature: 0, source: "environment", version: 0, updated_by: null,
  updated_at: null, error: null, can_store_api_key: true, allowed_hosts: [], auto_investigate: true,
  auto_investigate_min_severity: "medium", max_iterations: 3, max_tool_calls_per_iteration: 4,
  confidence_threshold: 0.6, run_timeout_seconds: 300, max_context_tokens: 12000,
  remediation_allowlist: ["payment-service"],
};

describe("LLM provider settings", () => {
  it("lets an admin switch to a local server and sends the key only once", async () => {
    const calls = mockApi(...session("admin"), (url, init) => {
      if (url.pathname !== "/api/v1/agent/settings") return undefined;
      if (init.method === "PUT") {
        return { ...settings, provider: "openai_compatible", model: "qwen2.5-7b-instruct",
          base_url: "http://host.docker.internal:1234/v1", api_key_configured: true, source: "dashboard",
          version: 1, updated_by: "admin" };
      }
      return settings;
    });
    renderAt("/settings");
    await userEvent.click(await screen.findByRole("button", { name: "Change provider" }));
    const dialog = await screen.findByRole("dialog");
    await userEvent.selectOptions(within(dialog).getByLabelText("Provider"), "openai_compatible");
    await userEvent.click(within(dialog).getByRole("button", { name: "LM Studio" }));
    await userEvent.type(within(dialog).getByLabelText("API key"), "sk-local");
    await userEvent.click(within(dialog).getByRole("button", { name: "Save and apply" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    const put = calls.find((c) => c.method === "PUT");
    expect(put?.body).toEqual({
      provider: "openai_compatible", base_url: "http://host.docker.internal:1234/v1", model: "qwen2.5-7b-instruct",
      structured_method: "json_schema", temperature: 0, api_key: "sk-local",
    });
    expect(await screen.findByText(/dashboard · admin/)).toBeInTheDocument();
    expect(screen.queryByText("sk-local")).not.toBeInTheDocument();
  });

  it("does not offer provider changes to engineers", async () => {
    mockApi(...session("engineer"), (url) => (url.pathname === "/api/v1/agent/settings" ? settings : undefined));
    renderAt("/settings");
    expect(await screen.findByText("agentops-deterministic-v1")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Change provider" })).not.toBeInTheDocument();
  });
});
