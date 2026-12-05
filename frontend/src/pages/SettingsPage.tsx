import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Pencil, Plug, Plus, RotateCcw, Send, Trash2 } from "lucide-react";
import { useState } from "react";

import { agent, keys, notifications, rules, users } from "@/api/endpoints";
import type { AgentSettings, Channel, ChannelKind, DetectionRule, ProviderUpdate, Role, Severity, StructuredMethod, User } from "@/api/types";
import { useAuth } from "@/auth/AuthContext";
import {
  Badge,
  Button,
  Card,
  CardHeader,
  Dialog,
  EmptyState,
  Field,
  InlineError,
  Input,
  KeyValue,
  PageHeader,
  QueryView,
  Select,
  Skeleton,
  Table,
  Tabs,
  Td,
  Th,
  Toggle,
} from "@/components/ui";
import { formatDateTime, humanize, timeAgo } from "@/lib/format";
import { P } from "@/lib/permissions";

type Tab = "ai" | "rules" | "channels" | "users";
const SEVERITIES: Severity[] = ["low", "medium", "high", "critical"];
const NOTIFICATION_TYPES = [
  "incident.created", "incident.escalated", "incident.failed", "incident.resolved",
  "approval.requested", "approval.decided", "remediation.executed", "remediation.failed",
];

// -- AI provider ------------------------------------------------------------------------------------
const PRESETS: { label: string; base_url: string; model: string; structured_method: StructuredMethod }[] = [
  { label: "OpenAI", base_url: "https://api.openai.com/v1", model: "gpt-4o-mini", structured_method: "function_calling" },
  { label: "LM Studio", base_url: "http://host.docker.internal:1234/v1", model: "qwen2.5-7b-instruct", structured_method: "json_schema" },
  { label: "Ollama", base_url: "http://host.docker.internal:11434/v1", model: "llama3.1:8b", structured_method: "function_calling" },
];

const OPENAI_DEFAULT = { base_url: "https://api.openai.com/v1", model: "gpt-4o-mini" };

function ProviderDialog({ current, onClose }: { current: AgentSettings; onClose: () => void }) {
  const queryClient = useQueryClient();
  const [provider, setProvider] = useState<ProviderUpdate["provider"]>(current.provider === "mock" ? "mock" : "openai_compatible");
  const [baseUrl, setBaseUrl] = useState(current.provider === "mock" ? OPENAI_DEFAULT.base_url : (current.base_url ?? ""));
  const [model, setModel] = useState(current.provider === "mock" ? OPENAI_DEFAULT.model : current.model);
  const [method, setMethod] = useState<StructuredMethod>(current.structured_method);
  const [temperature, setTemperature] = useState(String(current.temperature ?? 0));
  const [apiKey, setApiKey] = useState("");
  const [clearKey, setClearKey] = useState(false);

  const body = (): ProviderUpdate => ({
    provider,
    structured_method: method,
    temperature: Number(temperature) || 0,
    ...(provider === "openai_compatible" ? { base_url: baseUrl.trim(), model: model.trim() } : {}),
    ...(apiKey.trim() ? { api_key: apiKey.trim() } : clearKey ? { clear_api_key: true } : {}),
  });
  const check = useMutation({ mutationFn: () => agent.testProvider(body()) });
  const save = useMutation({
    mutationFn: () => agent.updateSettings(body()),
    onSuccess: (data) => {
      queryClient.setQueryData(keys.agentSettings, data);
      onClose();
    },
  });
  const incomplete = provider === "openai_compatible" && (!baseUrl.trim() || !model.trim());
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title="Change the LLM provider"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button icon={<Plug className="size-3.5" />} disabled={incomplete} loading={check.isPending} onClick={() => check.mutate()}>
            Test before saving
          </Button>
          <Button variant="primary" disabled={incomplete} loading={save.isPending} onClick={() => save.mutate()}>Save and apply</Button>
        </>
      }
    >
      <p className="mb-4 text-xs text-muted">
        Applies to every following LLM call without a restart and is stored for all agent replicas. The API key is
        encrypted at rest and never shown again.
      </p>
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="Provider">
          {(id) => (
            <Select id={id} value={provider} onChange={(e) => setProvider(e.target.value as ProviderUpdate["provider"])}>
              <option value="mock">Deterministic mock (offline)</option>
              <option value="openai_compatible">OpenAI-compatible API</option>
            </Select>
          )}
        </Field>
        {provider === "openai_compatible" && (
          <>
            <div className="flex flex-col gap-1.5">
              <span className="text-xs font-medium text-muted">Presets</span>
              <div className="flex flex-wrap gap-2">
                {PRESETS.map((p) => (
                  <Button
                    key={p.label}
                    size="sm"
                    variant="ghost"
                    onClick={() => {
                      setBaseUrl(p.base_url);
                      setModel(p.model);
                      setMethod(p.structured_method);
                    }}
                  >
                    {p.label}
                  </Button>
                ))}
              </div>
            </div>
            <Field label="Base URL" hint={current.allowed_hosts?.length ? `Allowed hosts: ${current.allowed_hosts.join(", ")}` : "Link-local and cloud metadata addresses are refused"}>
              {(id) => <Input id={id} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />}
            </Field>
            <Field label="Model">{(id) => <Input id={id} value={model} onChange={(e) => setModel(e.target.value)} />}</Field>
            <Field label="API key" hint={current.api_key_configured ? "Leave empty to keep the stored key (same server only)" : "Optional for local servers"}>
              {(id) => (
                <Input
                  id={id}
                  type="password"
                  autoComplete="off"
                  placeholder={current.api_key_configured ? "•••••••• (stored)" : "sk-..."}
                  value={apiKey}
                  disabled={clearKey || current.can_store_api_key === false}
                  onChange={(e) => setApiKey(e.target.value)}
                />
              )}
            </Field>
            {current.api_key_configured && (
              <div className="flex items-end pb-2">
                <Toggle checked={clearKey} onChange={(v) => { setClearKey(v); if (v) setApiKey(""); }} label="Remove the stored key" />
              </div>
            )}
            <Field label="Structured output">
              {(id) => (
                <Select id={id} value={method} onChange={(e) => setMethod(e.target.value as StructuredMethod)}>
                  <option value="function_calling">Function calling</option>
                  <option value="json_schema">JSON schema</option>
                  <option value="json_mode">JSON mode</option>
                </Select>
              )}
            </Field>
            <Field label="Temperature" hint="0 gives the most repeatable analyses">
              {(id) => <Input id={id} type="number" min={0} max={2} step={0.1} value={temperature} onChange={(e) => setTemperature(e.target.value)} />}
            </Field>
          </>
        )}
      </div>
      {current.can_store_api_key === false && provider === "openai_compatible" && (
        <p className="mt-4 text-xs text-warn">SETTINGS_ENCRYPTION_KEY is not configured on the agent service, so an API key cannot be stored from here.</p>
      )}
      {check.data && (
        <p className="mt-4 rounded-md border border-ok/30 bg-ok/10 px-3 py-2 text-xs text-ok">
          Reachable: {String(check.data.provider ?? "")} / {String(check.data.model ?? "")} replied “{String(check.data.reply ?? "")}”.
        </p>
      )}
      <div className="mt-4 space-y-2">
        <InlineError error={check.error} />
        <InlineError error={save.error} />
      </div>
    </Dialog>
  );
}

function AiSettings() {
  const { can } = useAuth();
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const settings = useQuery({ queryKey: keys.agentSettings, queryFn: agent.settings });
  const test = useMutation({ mutationFn: () => agent.testProvider() });
  const reset = useMutation({
    mutationFn: agent.resetSettings,
    onSuccess: (data) => queryClient.setQueryData(keys.agentSettings, data),
  });
  const writable = can(P.settingsWrite);
  return (
    <Card>
      <CardHeader
        title="LLM provider and agent limits"
        description="The provider can be changed here at runtime; agent limits come from the agent service environment (AGENT_*)"
        actions={
          writable && (
            <div className="flex gap-2">
              <Button size="sm" icon={<Plug className="size-3.5" />} loading={test.isPending} onClick={() => test.mutate()}>
                Test connection
              </Button>
              <Button size="sm" variant="primary" icon={<Pencil className="size-3.5" />} disabled={!settings.data} onClick={() => setEditing(true)}>
                Change provider
              </Button>
            </div>
          )
        }
      />
      <div className="space-y-4 p-5">
        {test.data && (
          <p className="rounded-md border border-ok/30 bg-ok/10 px-3 py-2 text-xs text-ok">
            Connected: {String(test.data.provider ?? "")} / {String(test.data.model ?? "")} replied “{String(test.data.reply ?? "")}”.
          </p>
        )}
        <InlineError error={test.error} />
        <InlineError error={reset.error} />
        <QueryView query={settings} skeleton={<Skeleton className="h-48" />}>
          {(s) => (
            <>
              {s.error && <p className="rounded-md border border-warn/30 bg-warn/10 px-3 py-2 text-xs text-warn">{s.error}</p>}
              <KeyValue
                items={[
                  ["Provider", <Badge key="p" tone={s.provider === "mock" ? "neutral" : "accent"}>{s.provider}</Badge>],
                  [
                    "Configured by",
                    s.source === "dashboard" ? (
                      <span key="src" className="flex flex-wrap items-center gap-2">
                        dashboard{s.updated_by ? ` · ${s.updated_by}` : ""}{s.updated_at ? ` · ${formatDateTime(s.updated_at)}` : ""}
                        {writable && (
                          <Button size="sm" variant="ghost" icon={<RotateCcw className="size-3.5" />} loading={reset.isPending} onClick={() => reset.mutate()}>
                            Use environment settings
                          </Button>
                        )}
                      </span>
                    ) : (
                      "environment (LLM_* variables)"
                    ),
                  ],
                  ["Model", s.model],
                  ["Base URL", s.base_url ?? "–"],
                  ["API key", s.api_key_configured ? "configured (never shown)" : "not configured"],
                  ["Structured output", s.structured_method],
                  ["Automatic investigation", s.auto_investigate ? `on, from ${s.auto_investigate_min_severity} severity` : "off"],
                  ["Loop limits", `${s.max_iterations} iterations · ${s.max_tool_calls_per_iteration} tool calls each · ${s.run_timeout_seconds}s timeout`],
                  ["Confidence threshold", `${Math.round(s.confidence_threshold * 100)}%`],
                  ["Context budget", `${s.max_context_tokens.toLocaleString()} tokens`],
                  ["Remediation allowlist", s.remediation_allowlist.join(", ")],
                ]}
              />
            </>
          )}
        </QueryView>
      </div>
      {editing && settings.data && <ProviderDialog current={settings.data} onClose={() => setEditing(false)} />}
    </Card>
  );
}

// -- detection rules --------------------------------------------------------------------------------
function RuleRow({ rule, editable }: { rule: DetectionRule; editable: boolean }) {
  const queryClient = useQueryClient();
  const [params, setParams] = useState<Record<string, string>>(
    Object.fromEntries(Object.entries(rule.params).map(([k, v]) => [k, String(v)])),
  );
  const [cooldown, setCooldown] = useState(String(rule.cooldown_seconds));
  const update = useMutation({
    mutationFn: (body: Parameters<typeof rules.update>[1]) => rules.update(rule.id, body),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: keys.rules }),
  });
  const dirty =
    cooldown !== String(rule.cooldown_seconds) || Object.entries(params).some(([k, v]) => v !== String(rule.params[k]));
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm font-medium">{rule.name}</p>
          <p className="text-xs text-muted">{rule.description}</p>
          <p className="mt-1 font-mono text-[11px] text-muted">{rule.id} · {rule.kind}</p>
        </div>
        <div className="flex items-center gap-3">
          <Select aria-label={`${rule.name} severity`} className="h-8 w-28 text-xs" disabled={!editable} value={rule.severity} onChange={(e) => update.mutate({ severity: e.target.value as Severity })}>
            {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
          </Select>
          <Toggle label={`${rule.name} enabled`} checked={rule.enabled} disabled={!editable || update.isPending} onChange={(enabled) => update.mutate({ enabled })} />
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        {Object.keys(rule.params).map((key) => (
          <label key={key} className="flex flex-col gap-1 text-[11px] text-muted">
            {humanize(key)}
            <Input className="h-8 w-32 text-xs" type="number" step="any" disabled={!editable} value={params[key] ?? ""} onChange={(e) => setParams({ ...params, [key]: e.target.value })} />
          </label>
        ))}
        <label className="flex flex-col gap-1 text-[11px] text-muted">
          Cooldown (s)
          <Input className="h-8 w-28 text-xs" type="number" min={10} disabled={!editable} value={cooldown} onChange={(e) => setCooldown(e.target.value)} />
        </label>
        {editable && dirty && (
          <Button
            size="sm"
            variant="primary"
            loading={update.isPending}
            onClick={() =>
              update.mutate({
                params: Object.fromEntries(Object.entries(params).map(([k, v]) => [k, Number(v)])),
                cooldown_seconds: Number(cooldown),
              })
            }
          >
            Save
          </Button>
        )}
      </div>
      <div className="mt-2"><InlineError error={update.error} /></div>
    </Card>
  );
}

function RulesSettings() {
  const { can } = useAuth();
  const list = useQuery({ queryKey: keys.rules, queryFn: rules.list });
  const editable = can(P.settingsWrite);
  return (
    <div className="space-y-3">
      {!editable && <p className="text-xs text-muted">Read-only: changing rules requires the settings:write permission.</p>}
      <QueryView query={list} skeleton={<Skeleton className="h-64" />}>
        {(items) => <>{items.map((r) => <RuleRow key={`${r.id}-${JSON.stringify(r.params)}-${r.cooldown_seconds}`} rule={r} editable={editable} />)}</>}
      </QueryView>
    </div>
  );
}

// -- notification channels --------------------------------------------------------------------------
function ChannelDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [kind, setKind] = useState<ChannelKind>("webhook");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [secretEnv, setSecretEnv] = useState("NOTIFY_WEBHOOK_SECRET");
  const [slackEnv, setSlackEnv] = useState("SLACK_WEBHOOK_URL");
  const [recipients, setRecipients] = useState("");
  const [minSeverity, setMinSeverity] = useState<Severity>("low");
  const [events, setEvents] = useState<string[]>([]);
  const create = useMutation({
    mutationFn: () =>
      notifications.createChannel({
        kind,
        name,
        min_severity: minSeverity,
        events,
        config:
          kind === "webhook"
            ? { url, secret_env: secretEnv || null }
            : kind === "slack"
              ? { webhook_url_env: slackEnv }
              : { recipients: recipients.split(",").map((r) => r.trim()).filter(Boolean) },
      }),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.channels });
      onClose();
    },
  });
  return (
    <Dialog
      open
      wide
      onClose={onClose}
      title="Add a notification channel"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" disabled={!name.trim()} loading={create.isPending} onClick={() => create.mutate()}>Create channel</Button>
        </>
      }
    >
      <div className="grid gap-4 md:grid-cols-2">
        <Field label="Type">
          {(id) => (
            <Select id={id} value={kind} onChange={(e) => setKind(e.target.value as ChannelKind)}>
              <option value="webhook">Webhook (HMAC-signed)</option>
              <option value="slack">Slack</option>
              <option value="email">Email</option>
            </Select>
          )}
        </Field>
        <Field label="Name">{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} />}</Field>
        {kind === "webhook" && (
          <>
            <Field label="URL" hint="Must resolve to a public address unless allowlisted">
              {(id) => <Input id={id} placeholder="https://example.com/hooks/agentops" value={url} onChange={(e) => setUrl(e.target.value)} />}
            </Field>
            <Field label="Signing secret environment variable" hint="The secret itself stays in the server environment">
              {(id) => <Input id={id} value={secretEnv} onChange={(e) => setSecretEnv(e.target.value)} />}
            </Field>
          </>
        )}
        {kind === "slack" && (
          <Field label="Webhook URL environment variable" hint="Holds the https://hooks.slack.com/... URL">
            {(id) => <Input id={id} value={slackEnv} onChange={(e) => setSlackEnv(e.target.value)} />}
          </Field>
        )}
        {kind === "email" && (
          <Field label="Recipients" hint="Comma-separated; SMTP is configured on the server">
            {(id) => <Input id={id} placeholder="oncall@example.com" value={recipients} onChange={(e) => setRecipients(e.target.value)} />}
          </Field>
        )}
        <Field label="Minimum severity">
          {(id) => (
            <Select id={id} value={minSeverity} onChange={(e) => setMinSeverity(e.target.value as Severity)}>
              {SEVERITIES.map((s) => <option key={s} value={s}>{s}</option>)}
            </Select>
          )}
        </Field>
      </div>
      <fieldset className="mt-4">
        <legend className="text-xs font-medium text-muted">Events (none selected = all)</legend>
        <div className="mt-2 flex flex-wrap gap-2">
          {NOTIFICATION_TYPES.map((t) => (
            <label key={t} className="flex items-center gap-1.5 text-xs">
              <input type="checkbox" checked={events.includes(t)} onChange={(e) => setEvents(e.target.checked ? [...events, t] : events.filter((x) => x !== t))} />
              {t}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="mt-4"><InlineError error={create.error} /></div>
    </Dialog>
  );
}

function ChannelCard({ channel }: { channel: Channel }) {
  const queryClient = useQueryClient();
  const [showDeliveries, setShowDeliveries] = useState(false);
  const invalidate = () => queryClient.invalidateQueries({ queryKey: keys.channels });
  const toggle = useMutation({ mutationFn: (enabled: boolean) => notifications.updateChannel(channel.id, { enabled }), onSettled: invalidate });
  const remove = useMutation({ mutationFn: () => notifications.deleteChannel(channel.id), onSettled: invalidate });
  const test = useMutation({ mutationFn: () => notifications.testChannel(channel.id) });
  const deliveries = useQuery({ queryKey: [...keys.channels, channel.id, "deliveries"], queryFn: () => notifications.deliveries(channel.id), enabled: showDeliveries });
  return (
    <Card className="p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <p className="flex items-center gap-2 text-sm font-medium">{channel.name} <Badge tone="accent">{channel.kind}</Badge></p>
          <p className="mt-1 font-mono text-[11px] text-muted">{JSON.stringify(channel.config)}</p>
          <p className="mt-1 text-[11px] text-muted">
            {channel.events.length ? channel.events.join(", ") : "all events"} · from {channel.min_severity} · by {channel.created_by}
          </p>
          {channel.problems.map((p) => <p key={p} className="mt-1 text-xs text-warn">{p}</p>)}
        </div>
        <div className="flex items-center gap-2">
          <Toggle label={`${channel.name} enabled`} checked={channel.enabled} onChange={(v) => toggle.mutate(v)} />
          <Button size="sm" icon={<Send className="size-3.5" />} loading={test.isPending} onClick={() => test.mutate()}>Test</Button>
          <Button size="sm" variant="ghost" onClick={() => setShowDeliveries((v) => !v)}>Deliveries</Button>
          <Button size="sm" variant="ghost" aria-label={`Delete ${channel.name}`} loading={remove.isPending} onClick={() => remove.mutate()}>
            <Trash2 className="size-3.5 text-bad" />
          </Button>
        </div>
      </div>
      {test.data && (
        <p className={test.data.delivered ? "mt-3 text-xs text-ok" : "mt-3 text-xs text-bad"}>
          {test.data.delivered ? `Test message delivered${test.data.status ? ` (HTTP ${test.data.status})` : ""}.` : `Test failed: ${test.data.error}`}
        </p>
      )}
      <InlineError error={test.error ?? toggle.error ?? remove.error} />
      {showDeliveries && (
        <div className="mt-3">
          <QueryView query={deliveries} skeleton={<Skeleton className="h-20" />}>
            {(rows) =>
              rows.length === 0 ? (
                <p className="text-xs text-muted">No deliveries yet.</p>
              ) : (
                <Table>
                  <thead><tr><Th>Created</Th><Th>Status</Th><Th>Attempts</Th><Th>Last error</Th></tr></thead>
                  <tbody>
                    {rows.map((d) => (
                      <tr key={d.id}>
                        <Td className="text-xs text-muted">{timeAgo(d.created_at)}</Td>
                        <Td><Badge tone={d.status === "delivered" ? "ok" : d.status === "failed" ? "bad" : "warn"}>{d.status}</Badge></Td>
                        <Td className="text-xs">{d.attempts}</Td>
                        <Td className="text-xs text-muted">{d.last_error ?? "–"}</Td>
                      </tr>
                    ))}
                  </tbody>
                </Table>
              )
            }
          </QueryView>
        </div>
      )}
    </Card>
  );
}

function ChannelSettings() {
  const { can } = useAuth();
  const [adding, setAdding] = useState(false);
  const list = useQuery({ queryKey: keys.channels, queryFn: notifications.channels, enabled: can(P.settingsWrite) });
  if (!can(P.settingsWrite)) return <EmptyState title="Requires the settings:write permission" description="Administrators manage notification channels." />;
  return (
    <div className="space-y-3">
      <div className="flex justify-between">
        <p className="text-xs text-muted">In-app notifications are always on; channels deliver the same events externally.</p>
        <Button size="sm" variant="primary" icon={<Plus className="size-3.5" />} onClick={() => setAdding(true)}>Add channel</Button>
      </div>
      <QueryView query={list} skeleton={<Skeleton className="h-32" />}>
        {(rows) =>
          rows.length === 0 ? <Card><EmptyState title="No channels configured" /></Card> : <>{rows.map((c) => <ChannelCard key={c.id} channel={c} />)}</>
        }
      </QueryView>
      {adding && <ChannelDialog onClose={() => setAdding(false)} />}
    </div>
  );
}

// -- users ------------------------------------------------------------------------------------------
function UserDialog({ onClose }: { onClose: () => void }) {
  const queryClient = useQueryClient();
  const [form, setForm] = useState({ email: "", full_name: "", password: "", role: "viewer" as Role });
  const create = useMutation({
    mutationFn: () => users.create(form),
    onSuccess: () => {
      void queryClient.invalidateQueries({ queryKey: keys.users });
      onClose();
    },
  });
  return (
    <Dialog
      open
      onClose={onClose}
      title="Create a user"
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>Cancel</Button>
          <Button variant="primary" loading={create.isPending} disabled={!form.email || !form.password} onClick={() => create.mutate()}>Create</Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label="Email">{(id) => <Input id={id} type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />}</Field>
        <Field label="Full name">{(id) => <Input id={id} value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />}</Field>
        <Field label="Initial password" hint="10+ characters with three of: lowercase, uppercase, digit, symbol">
          {(id) => <Input id={id} type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />}
        </Field>
        <Field label="Role">
          {(id) => (
            <Select id={id} value={form.role} onChange={(e) => setForm({ ...form, role: e.target.value as Role })}>
              <option value="viewer">viewer</option>
              <option value="engineer">engineer</option>
              <option value="admin">admin</option>
            </Select>
          )}
        </Field>
        <InlineError error={create.error} />
      </div>
    </Dialog>
  );
}

function UserRow({ user, self }: { user: User; self: boolean }) {
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (body: Parameters<typeof users.update>[1]) => users.update(user.id, body),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.users }),
  });
  return (
    <tr>
      <Td>
        <p className="text-sm">{user.full_name || user.email}</p>
        <p className="text-[11px] text-muted">{user.email}</p>
        {update.error && <InlineError error={update.error} />}
      </Td>
      <Td>
        <Select aria-label={`${user.email} role`} className="h-8 w-32 text-xs" value={user.role} disabled={self || update.isPending} onChange={(e) => update.mutate({ role: e.target.value as Role })}>
          <option value="viewer">viewer</option>
          <option value="engineer">engineer</option>
          <option value="admin">admin</option>
        </Select>
      </Td>
      <Td><Toggle label={`${user.email} active`} checked={user.is_active} disabled={self || update.isPending} onChange={(is_active) => update.mutate({ is_active })} /></Td>
      <Td className="text-xs text-muted">{user.last_login_at ? formatDateTime(user.last_login_at) : "never"}</Td>
    </tr>
  );
}

function UserSettings() {
  const { can, user: me } = useAuth();
  const [adding, setAdding] = useState(false);
  const list = useQuery({ queryKey: keys.users, queryFn: () => users.list(), enabled: can(P.usersManage) });
  if (!can(P.usersManage)) return <EmptyState title="Requires the users:manage permission" description="Administrators manage user accounts and roles." />;
  return (
    <Card>
      <CardHeader title="Users" description="The last active admin cannot be demoted or deactivated" actions={<Button size="sm" variant="primary" icon={<Plus className="size-3.5" />} onClick={() => setAdding(true)}>Add user</Button>} />
      <QueryView query={list} skeleton={<Skeleton className="m-4 h-40" />}>
        {(page) => (
          <Table>
            <thead><tr><Th>User</Th><Th>Role</Th><Th>Active</Th><Th>Last login</Th></tr></thead>
            <tbody>{page.items.map((u) => <UserRow key={u.id} user={u} self={u.id === me?.id} />)}</tbody>
          </Table>
        )}
      </QueryView>
      {adding && <UserDialog onClose={() => setAdding(false)} />}
    </Card>
  );
}

export default function SettingsPage() {
  const [tab, setTab] = useState<Tab>("ai");
  return (
    <>
      <PageHeader title="Settings" description="AI provider, detection rules, notification channels and users." />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        items={[
          { value: "ai", label: "AI provider" },
          { value: "rules", label: "Detection rules" },
          { value: "channels", label: "Notification channels" },
          { value: "users", label: "Users" },
        ]}
      />
      <div className="mt-4">
        {tab === "ai" && <AiSettings />}
        {tab === "rules" && <RulesSettings />}
        {tab === "channels" && <ChannelSettings />}
        {tab === "users" && <UserSettings />}
      </div>
    </>
  );
}
