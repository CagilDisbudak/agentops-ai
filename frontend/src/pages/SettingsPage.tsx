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
  StatusText,
  Table,
  Tabs,
  Td,
  Th,
  Toggle,
} from "@/components/ui";
import { formatDateTime, humanize, timeAgo } from "@/lib/format";
import { ruleName, SEVERITY_KEYS } from "@/lib/narrative";
import { P } from "@/lib/permissions";
import { translated, useT } from "@/i18n";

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
  const t = useT();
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
      title={t("ai.dialog.title")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button icon={<Plug className="size-3.5" />} disabled={incomplete} loading={check.isPending} onClick={() => check.mutate()}>
            {t("ai.dialog.test")}
          </Button>
          <Button variant="primary" disabled={incomplete} loading={save.isPending} onClick={() => save.mutate()}>{t("ai.dialog.save")}</Button>
        </>
      }
    >
      <p className="mb-4 text-xs text-muted">
        {t("ai.dialog.intro")}
      </p>
      <div className="grid gap-4 md:grid-cols-2">
        <Field label={t("ai.provider")}>
          {(id) => (
            <Select id={id} value={provider} onChange={(e) => setProvider(e.target.value as ProviderUpdate["provider"])}>
              <option value="mock">{t("ai.provider.mock")}</option>
              <option value="openai_compatible">{t("ai.provider.openai")}</option>
            </Select>
          )}
        </Field>
        {provider === "openai_compatible" && (
          <>
            <div className="flex flex-col gap-1.5">
              <span className="text-sm font-medium text-fg">{t("ai.presets")}</span>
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
            <Field label={t("ai.baseUrl")} hint={current.allowed_hosts?.length ? t("ai.baseUrl.allowed", { hosts: current.allowed_hosts.join(", ") }) : t("ai.baseUrl.hint")}>
              {(id) => <Input id={id} value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />}
            </Field>
            <Field label={t("ai.model")}>{(id) => <Input id={id} value={model} onChange={(e) => setModel(e.target.value)} />}</Field>
            <Field label={t("ai.apiKey")} hint={current.api_key_configured ? t("ai.apiKey.keep") : t("ai.apiKey.optional")}>
              {(id) => (
                <Input
                  id={id}
                  type="password"
                  autoComplete="off"
                  placeholder={current.api_key_configured ? t("ai.apiKey.stored") : "sk-..."}
                  value={apiKey}
                  disabled={clearKey || current.can_store_api_key === false}
                  onChange={(e) => setApiKey(e.target.value)}
                />
              )}
            </Field>
            {current.api_key_configured && (
              <div className="flex items-end pb-2">
                <Toggle checked={clearKey} onChange={(v) => { setClearKey(v); if (v) setApiKey(""); }} label={t("ai.apiKey.remove")} />
              </div>
            )}
            <Field label={t("ai.structured")}>
              {(id) => (
                <Select id={id} value={method} onChange={(e) => setMethod(e.target.value as StructuredMethod)}>
                  <option value="function_calling">{t("ai.structured.function")}</option>
                  <option value="json_schema">{t("ai.structured.schema")}</option>
                  <option value="json_mode">{t("ai.structured.json")}</option>
                </Select>
              )}
            </Field>
            <Field label={t("ai.temperature")} hint={t("ai.temperature.hint")}>
              {(id) => <Input id={id} type="number" min={0} max={2} step={0.1} value={temperature} onChange={(e) => setTemperature(e.target.value)} />}
            </Field>
          </>
        )}
      </div>
      {current.can_store_api_key === false && provider === "openai_compatible" && (
        <p className="mt-4 text-sm text-warn">{t("ai.noEncryption")}</p>
      )}
      {check.data && (
        <p className="mt-4 rounded-md border border-ok/30 bg-ok/10 px-3 py-2 text-xs text-ok">
          {t("ai.reachable", { provider: String(check.data.provider ?? ""), model: String(check.data.model ?? ""), reply: String(check.data.reply ?? "") })}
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
  const t = useT();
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
        title={t("ai.title")}
        description={t("ai.description")}
        actions={
          writable && (
            <div className="flex gap-2">
              <Button size="sm" icon={<Plug className="size-3.5" />} loading={test.isPending} onClick={() => test.mutate()}>
                {t("ai.test")}
              </Button>
              <Button size="sm" variant="primary" icon={<Pencil className="size-3.5" />} disabled={!settings.data} onClick={() => setEditing(true)}>
                {t("ai.change")}
              </Button>
            </div>
          )
        }
      />
      <div className="space-y-4 p-5">
        {test.data && (
          <p className="rounded-md border border-ok/30 bg-ok/10 px-3 py-2 text-xs text-ok">
            {t("ai.connected", { provider: String(test.data.provider ?? ""), model: String(test.data.model ?? ""), reply: String(test.data.reply ?? "") })}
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
                  [t("ai.provider"), <Badge key="p">{s.provider}</Badge>],
                  [
                    t("ai.configuredBy"),
                    s.source === "dashboard" ? (
                      <span key="src" className="flex flex-wrap items-center gap-2">
                        {t("ai.source.dashboard")}{s.updated_by ? ` · ${s.updated_by}` : ""}{s.updated_at ? ` · ${formatDateTime(s.updated_at)}` : ""}
                        {writable && (
                          <Button size="sm" variant="ghost" icon={<RotateCcw className="size-3.5" />} loading={reset.isPending} onClick={() => reset.mutate()}>
                            {t("ai.useEnvironment")}
                          </Button>
                        )}
                      </span>
                    ) : (
                      t("ai.source.environment")
                    ),
                  ],
                  [t("ai.model"), s.model],
                  [t("ai.baseUrl"), s.base_url ?? "–"],
                  [t("ai.apiKey"), s.api_key_configured ? t("ai.apiKey.configured") : t("ai.apiKey.none")],
                  [t("ai.structured"), s.structured_method],
                  [t("ai.auto"), s.auto_investigate ? t("ai.auto.on", { severity: t(SEVERITY_KEYS[s.auto_investigate_min_severity]) }) : t("ai.auto.off")],
                  [t("ai.limits"), t("ai.limits.value", { iterations: s.max_iterations, tools: s.max_tool_calls_per_iteration, timeout: s.run_timeout_seconds })],
                  [t("ai.threshold"), `${Math.round(s.confidence_threshold * 100)}%`],
                  [t("ai.context"), t("ai.context.value", { n: s.max_context_tokens.toLocaleString() })],
                  [t("ai.allowlist"), s.remediation_allowlist.join(", ")],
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
  const t = useT();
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
          <p className="text-sm font-medium">{ruleName(rule.id, t)}</p>
          <p className="text-sm text-muted">{translated(`rule.desc.${rule.id}`, rule.description, t)}</p>
          <p className="mt-1 font-mono text-[11px] text-muted">{rule.id} · {rule.kind}</p>
        </div>
        <div className="flex items-center gap-3">
          <Select aria-label={t("rules.severityLabel", { name: ruleName(rule.id, t) })} className="w-32" disabled={!editable} value={rule.severity} onChange={(e) => update.mutate({ severity: e.target.value as Severity })}>
            {SEVERITIES.map((s) => <option key={s} value={s}>{t(SEVERITY_KEYS[s])}</option>)}
          </Select>
          <Toggle label={t("rules.enabledLabel", { name: ruleName(rule.id, t) })} checked={rule.enabled} disabled={!editable || update.isPending} onChange={(enabled) => update.mutate({ enabled })} />
        </div>
      </div>
      <div className="mt-3 flex flex-wrap items-end gap-3">
        {Object.keys(rule.params).map((key) => (
          <label key={key} className="flex flex-col gap-1 text-[11px] text-muted">
            {translated(`rule.param.${key}`, humanize(key), t)}
            <Input className="h-8 w-32 text-xs" type="number" step="any" disabled={!editable} value={params[key] ?? ""} onChange={(e) => setParams({ ...params, [key]: e.target.value })} />
          </label>
        ))}
        <label className="flex flex-col gap-1 text-[11px] text-muted">
          {t("rules.cooldown")}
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
            {t("common.save")}
          </Button>
        )}
      </div>
      <div className="mt-2"><InlineError error={update.error} /></div>
    </Card>
  );
}

function RulesSettings() {
  const t = useT();
  const { can } = useAuth();
  const list = useQuery({ queryKey: keys.rules, queryFn: rules.list });
  const editable = can(P.settingsWrite);
  return (
    <div className="space-y-3">
      {!editable && <p className="text-sm text-muted">{t("rules.readOnly")}</p>}
      <QueryView query={list} skeleton={<Skeleton className="h-64" />}>
        {(items) => <>{items.map((r) => <RuleRow key={`${r.id}-${JSON.stringify(r.params)}-${r.cooldown_seconds}`} rule={r} editable={editable} />)}</>}
      </QueryView>
    </div>
  );
}

// -- notification channels --------------------------------------------------------------------------
function ChannelDialog({ onClose }: { onClose: () => void }) {
  const t = useT();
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
      title={t("channels.dialog.title")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" disabled={!name.trim()} loading={create.isPending} onClick={() => create.mutate()}>{t("channels.create")}</Button>
        </>
      }
    >
      <div className="grid gap-4 md:grid-cols-2">
        <Field label={t("channels.type")}>
          {(id) => (
            <Select id={id} value={kind} onChange={(e) => setKind(e.target.value as ChannelKind)}>
              <option value="webhook">{t("channels.webhook")}</option>
              <option value="slack">Slack</option>
              <option value="email">{t("channels.email")}</option>
            </Select>
          )}
        </Field>
        <Field label={t("channels.name")}>{(id) => <Input id={id} value={name} onChange={(e) => setName(e.target.value)} />}</Field>
        {kind === "webhook" && (
          <>
            <Field label="URL" hint={t("channels.url.hint")}>
              {(id) => <Input id={id} placeholder="https://example.com/hooks/agentops" value={url} onChange={(e) => setUrl(e.target.value)} />}
            </Field>
            <Field label={t("channels.secretEnv")} hint={t("channels.secretEnv.hint")}>
              {(id) => <Input id={id} value={secretEnv} onChange={(e) => setSecretEnv(e.target.value)} />}
            </Field>
          </>
        )}
        {kind === "slack" && (
          <Field label={t("channels.slackEnv")} hint={t("channels.slackEnv.hint")}>
            {(id) => <Input id={id} value={slackEnv} onChange={(e) => setSlackEnv(e.target.value)} />}
          </Field>
        )}
        {kind === "email" && (
          <Field label={t("channels.recipients")} hint={t("channels.recipients.hint")}>
            {(id) => <Input id={id} placeholder="oncall@example.com" value={recipients} onChange={(e) => setRecipients(e.target.value)} />}
          </Field>
        )}
        <Field label={t("channels.minSeverity")}>
          {(id) => (
            <Select id={id} value={minSeverity} onChange={(e) => setMinSeverity(e.target.value as Severity)}>
              {SEVERITIES.map((s) => <option key={s} value={s}>{t(SEVERITY_KEYS[s])}</option>)}
            </Select>
          )}
        </Field>
      </div>
      <fieldset className="mt-4">
        <legend className="text-sm font-medium text-fg">{t("channels.events")}</legend>
        <div className="mt-2 flex flex-wrap gap-3">
          {NOTIFICATION_TYPES.map((type) => (
            <label key={type} className="flex items-center gap-1.5 text-sm">
              <input type="checkbox" checked={events.includes(type)} onChange={(e) => setEvents(e.target.checked ? [...events, type] : events.filter((x) => x !== type))} />
              {type}
            </label>
          ))}
        </div>
      </fieldset>
      <div className="mt-4"><InlineError error={create.error} /></div>
    </Dialog>
  );
}

function ChannelCard({ channel }: { channel: Channel }) {
  const t = useT();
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
          <p className="flex items-center gap-2 text-sm font-medium">{channel.name} <Badge>{channel.kind}</Badge></p>
          <p className="mt-1 font-mono text-[11px] text-muted">{JSON.stringify(channel.config)}</p>
          <p className="mt-1 text-[11px] text-muted">
            {channel.events.length ? channel.events.join(", ") : t("channels.allEvents")} · {t("channels.from", { severity: t(SEVERITY_KEYS[channel.min_severity]) })} · {channel.created_by}
          </p>
          {channel.problems.map((p) => <p key={p} className="mt-1 text-xs text-warn">{p}</p>)}
        </div>
        <div className="flex items-center gap-2">
          <Toggle label={t("rules.enabledLabel", { name: channel.name })} checked={channel.enabled} onChange={(v) => toggle.mutate(v)} />
          <Button size="sm" icon={<Send className="size-3.5" />} loading={test.isPending} onClick={() => test.mutate()}>{t("channels.test")}</Button>
          <Button size="sm" variant="ghost" onClick={() => setShowDeliveries((v) => !v)}>{t("channels.deliveries")}</Button>
          <Button size="sm" variant="ghost" aria-label={t("kb.deleteLabel", { title: channel.name })} loading={remove.isPending} onClick={() => remove.mutate()}>
            <Trash2 className="size-3.5 text-bad" />
          </Button>
        </div>
      </div>
      {test.data && (
        <p className={test.data.delivered ? "mt-3 text-xs text-ok" : "mt-3 text-xs text-bad"}>
          {test.data.delivered ? t("channels.test.ok", { status: test.data.status ? ` (HTTP ${test.data.status})` : "" }) : t("channels.test.failed", { error: test.data.error ?? "" })}
        </p>
      )}
      <InlineError error={test.error ?? toggle.error ?? remove.error} />
      {showDeliveries && (
        <div className="mt-3">
          <QueryView query={deliveries} skeleton={<Skeleton className="h-20" />}>
            {(rows) =>
              rows.length === 0 ? (
                <p className="text-sm text-muted">{t("channels.noDeliveries")}</p>
              ) : (
                <Table>
                  <thead><tr><Th>{t("incidents.col.created")}</Th><Th>{t("incidents.status")}</Th><Th>{t("channels.attempts")}</Th><Th>{t("channels.lastError")}</Th></tr></thead>
                  <tbody>
                    {rows.map((d) => (
                      <tr key={d.id}>
                        <Td className="text-xs text-muted">{timeAgo(d.created_at)}</Td>
                        <Td><StatusText tone={d.status === "delivered" ? "ok" : d.status === "failed" ? "bad" : "warn"}>{d.status}</StatusText></Td>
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
  const t = useT();
  const { can } = useAuth();
  const [adding, setAdding] = useState(false);
  const list = useQuery({ queryKey: keys.channels, queryFn: notifications.channels, enabled: can(P.settingsWrite) });
  if (!can(P.settingsWrite)) return <EmptyState title={t("common.adminOnly")} description={t("channels.adminOnly")} />;
  return (
    <div className="space-y-3">
      <div className="flex justify-between">
        <p className="text-sm text-muted">{t("channels.intro")}</p>
        <Button size="sm" variant="primary" icon={<Plus className="size-3.5" />} onClick={() => setAdding(true)}>{t("channels.add")}</Button>
      </div>
      <QueryView query={list} skeleton={<Skeleton className="h-32" />}>
        {(rows) =>
          rows.length === 0 ? <Card><EmptyState title={t("channels.empty")} /></Card> : <>{rows.map((c) => <ChannelCard key={c.id} channel={c} />)}</>
        }
      </QueryView>
      {adding && <ChannelDialog onClose={() => setAdding(false)} />}
    </div>
  );
}

// -- users ------------------------------------------------------------------------------------------
function UserDialog({ onClose }: { onClose: () => void }) {
  const t = useT();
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
      title={t("users.dialog.title")}
      footer={
        <>
          <Button variant="ghost" onClick={onClose}>{t("common.cancel")}</Button>
          <Button variant="primary" loading={create.isPending} disabled={!form.email || !form.password} onClick={() => create.mutate()}>{t("common.create")}</Button>
        </>
      }
    >
      <div className="space-y-4">
        <Field label={t("login.email")}>{(id) => <Input id={id} type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} />}</Field>
        <Field label={t("users.fullName")}>{(id) => <Input id={id} value={form.full_name} onChange={(e) => setForm({ ...form, full_name: e.target.value })} />}</Field>
        <Field label={t("users.password")} hint={t("users.password.hint")}>
          {(id) => <Input id={id} type="password" autoComplete="new-password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />}
        </Field>
        <Field label={t("users.role")}>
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
  const t = useT();
  const queryClient = useQueryClient();
  const update = useMutation({
    mutationFn: (body: Parameters<typeof users.update>[1]) => users.update(user.id, body),
    onSettled: () => queryClient.invalidateQueries({ queryKey: keys.users }),
  });
  return (
    <tr>
      <Td>
        <p className="text-[15px]">{user.full_name || user.email}</p>
        <p className="text-xs text-muted">{user.email}</p>
        {update.error && <InlineError error={update.error} />}
      </Td>
      <Td>
        <Select aria-label={t("users.roleLabel", { email: user.email })} className="h-8 w-44 text-sm" value={user.role} disabled={self || update.isPending} onChange={(e) => update.mutate({ role: e.target.value as Role })}>
          <option value="viewer">{t("role.viewer")}</option>
          <option value="engineer">{t("role.engineer")}</option>
          <option value="admin">{t("role.admin")}</option>
        </Select>
      </Td>
      <Td><Toggle label={t("users.activeLabel", { email: user.email })} checked={user.is_active} disabled={self || update.isPending} onChange={(is_active) => update.mutate({ is_active })} /></Td>
      <Td className="text-xs text-muted">{user.last_login_at ? formatDateTime(user.last_login_at) : t("users.never")}</Td>
    </tr>
  );
}

function UserSettings() {
  const t = useT();
  const { can, user: me } = useAuth();
  const [adding, setAdding] = useState(false);
  const list = useQuery({ queryKey: keys.users, queryFn: () => users.list(), enabled: can(P.usersManage) });
  if (!can(P.usersManage)) return <EmptyState title={t("common.adminOnly")} description={t("users.adminOnly")} />;
  return (
    <Card>
      <CardHeader title={t("users.title")} description={t("users.description")} actions={<Button size="sm" variant="primary" icon={<Plus className="size-3.5" />} onClick={() => setAdding(true)}>{t("users.add")}</Button>} />
      <QueryView query={list} skeleton={<Skeleton className="m-4 h-40" />}>
        {(page) => (
          <Table>
            <thead><tr><Th>{t("users.col.user")}</Th><Th>{t("users.role")}</Th><Th>{t("users.col.active")}</Th><Th>{t("users.col.lastLogin")}</Th></tr></thead>
            <tbody>{page.items.map((u) => <UserRow key={u.id} user={u} self={u.id === me?.id} />)}</tbody>
          </Table>
        )}
      </QueryView>
      {adding && <UserDialog onClose={() => setAdding(false)} />}
    </Card>
  );
}

export default function SettingsPage() {
  const t = useT();
  const [tab, setTab] = useState<Tab>("ai");
  return (
    <>
      <PageHeader title={t("settings.title")} description={t("settings.description")} />
      <Tabs<Tab>
        value={tab}
        onChange={setTab}
        items={[
          { value: "ai", label: t("settings.tab.ai") },
          { value: "rules", label: t("settings.tab.rules") },
          { value: "channels", label: t("settings.tab.channels") },
          { value: "users", label: t("users.title") },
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
