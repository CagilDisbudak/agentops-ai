# Frontend (dashboard)

React 19 + TypeScript (strict) + Vite 8, Tailwind CSS 4, TanStack Query 5, React Router 8, Recharts 3, lucide icons.
Production: static build served by unprivileged nginx, which proxies `/api` and `/ws` to the
gateway, so the browser talks to a single origin (no CORS) under a strict Content Security Policy.

```text
frontend/
├── index.html
├── vite.config.ts            # /api and /ws proxied to the gateway in dev (AGENTOPS_GATEWAY, default :8000); vitest config
├── nginx/default.conf.template / Dockerfile   # production image: SPA fallback, CSP + security headers, asset caching, /healthz;
│                                              # gateway resolved per request (GATEWAY_UPSTREAM, container DNS)
└── src/
    ├── main.tsx              # QueryClient (no retries on 4xx), AuthProvider
    ├── App.tsx               # route table, RequireAuth guard, lazy-loaded pages
    ├── api/
    │   ├── client.ts         # fetch wrapper: bearer token, single-flight refresh on 401, problem+json → ApiError, downloads
    │   ├── types.ts          # DTOs mirroring the backend schemas
    │   └── endpoints.ts      # one function per endpoint + centralised query keys
    ├── auth/AuthContext.tsx  # login / logout / session restore / can(permission)
    ├── hooks/
    │   ├── socket.ts         # one shared WebSocket: first-frame auth, re-auth on token rotation, backoff reconnect
    │   └── useLive.ts        # useChannel, useLiveInvalidate (coalesced cache invalidation), useSocketState
    ├── components/
    │   ├── ui/               # dependency-free primitives in the shadcn/ui style (Button, Card, Dialog, Tabs, Table, …)
    │   ├── layout/AppShell   # top navigation (permission-aware; AI and admin pages in menus, a drawer on narrow
    │   │                     # screens), live indicator, notification bell, user menu
    │   ├── badges.tsx        # severity / status / risk / level badges
    │   ├── charts.tsx        # KpiCard, TimeSeriesChart, StackedBars
    │   ├── DependencyGraph   # layered SVG: callers left of their dependencies, colour = health
    │   ├── ServiceMap        # the overview's live map of the demo shop: moving traffic, shock waves on a failure
    │   └── ApprovalCard      # action, reasoning, impact, risk, evidence, approve / reject dialog
    ├── pages/                # Login, Overview, LogExplorer, Services, Incidents, IncidentDetail, AgentRuns,
    │                         # KnowledgeBase, McpTools, ApprovalCenter, AuditLog, Settings, NotFound
    ├── lib/                  # format, permissions, incident state machine, narrative, story (an incident's
    │                         # milestones and phases, read from its timeline), localize, cn
    └── test/                 # vitest + Testing Library: client, socket, utilities, page flows against a fetch stub
```

## Language, theme and plain-language design

- **Languages:** English and Turkish (`src/i18n/en.ts`, `src/i18n/tr.ts`). Keys are typed: the Turkish catalog is a
  `Record<MessageKey, string>`, so a missing translation fails the type check. The language comes from
  `localStorage["agentops.lang"]`, else the browser language; the header and the sign-in page have a switch. Dates,
  numbers and durations follow the language (`lib/format.ts`). The AI's text (analysis, proposed fix, approval reasoning)
  is translated by the agent after each investigation and stored next to the English original; `lib/localize.ts`
  overlays the user's language when a translation exists (only text, never IDs, confidence or actions) and the
  incident page labels it "Automatic translation" with a switch to the original. Incident titles and rule names come
  from fixed detection templates and are translated in the dashboard (`incidentTitle`, `ruleName`).
  Timeline events are written from their type and structured data (`eventText`: status, rule, service, action),
  not from the backend's English message, so they read in the user's language; platform actors get translated names
  (`actorName`), a person's own words (comments, decision notes) are kept as written, and the AI agent's resolution
  summary is translated from its fixed shape (`resolutionText`).
  The incident report is shown the same way (`lib/report.ts`): summary, how it was fixed (each decision and execution,
  the verified recovery) and outcome are written from the report's structured facts, the root cause and
  recommendations come from the analysis translation. Downloads follow the UI language: the incident service writes
  the Turkish Markdown and PDF from the same facts (`report_tr.py`), with a Unicode font for the PDF.
  Notifications (`lib/notifications.ts`) and the evidence summaries of the detector and the evidence collector
  (`evidenceText`) are read back from their fixed English templates the same way. Texts the server sends for its own
  catalogue (detection rule descriptions, MCP tool descriptions, workflow stage names) have keys in the catalogs
  (`rule.desc.*`, `tool.desc.*`, `runs.node.*`) and fall back to the server's text for anything new (`translated`).
- **Themes:** dark (default) and light, switched with `data-theme` on `<html>` and stored in
  `localStorage["agentops.theme.v2"]` (the key was bumped when dark became the default, so earlier choices start
  over once). All colours are CSS variables in `index.css`; charts and the dependency graph use
  the same variables.
- **Plain language first:** `lib/narrative.ts` turns platform state into sentences — the incident stage
  (Detected → AI investigating → Your decision → Fixing → Resolved), what happens next and who has to act, confidence
  in words ("Very likely"), actions as sentences ("Restart payment-service"), risk with an explanation, and evidence
  kinds. Pages lead with a status sentence and a single primary action; technical detail (evidence IDs, timelines,
  charts, raw parameters) sits in collapsed sections (`Collapsible`, lazily rendered where it fetches data), and terms
  such as MTTR have an `InfoTip`.

## Visual system

"Mission control": a near-black ground, quiet panels separated by 1px lines, and colour that always means something.

- **Colour:** greys for structure (`surface-0` page, `surface-1` panels and inputs, `surface-2` hover/selected,
  `surface-3` tracks, `border`). Status colours carry meaning only: green (`ok`) healthy, amber (`warn`) a person has
  to decide, red (`bad`) a problem, violet (`ai`) the AI speaking or working; blue (`accent`) is for links and focus.
  The light theme keeps the same structure and meanings.
- **Type:** Space Grotesk for headlines and big numbers, Inter for text, JetBrains Mono for IDs, times and
  measurements, all bundled with `@fontsource` (no external requests, so they fit the CSP and work offline).
- **Building blocks** in `components/ui`: `Button`, `Card`/`CardHeader`, `PageHeader`, `Band` (a page's hero area),
  `Eyebrow`, `LiveDot`, `BigValue`, `ConfidenceRing`, `Callout`, `Stepper`, `Meter`, `StatusText`, `Badge`, `Section`,
  `Collapsible`, `Tabs`, `Table`, `Dialog` (native modal `<dialog>`), `InfoTip`, form fields and loading / empty /
  error states.
- **Overview page:** one hero sentence, three big numbers and the live service map. During an incident the hero shows
  what broke, the AI's finding and the pending decision (*Approve and apply* / *Reject*), with what the AI did and the
  impact below; when everything is calm the last incident is told start to finish (`lib/story.ts`). Charts and the
  activity feed sit in a collapsed *Metrics* section.
- **Incident page:** the stage stepper, the approval card first when a fix waits for a decision, the analysis with a
  confidence ring and evidence cards, and the timeline grouped into phases with detector signals folded away. A
  resolved incident shows the total time to verified recovery and a proportional strip of where the time went.
- `components/CommandPalette.tsx`: ⌘K / Ctrl+K quick search over pages and incidents, fully keyboard driven.
- Motion only on live things (traffic on the service map, shock waves on a failing service, a pulse on what needs a
  person); all of it is switched off under `prefers-reduced-motion`.

## Conventions

- **Server state** lives in TanStack Query. WebSocket events invalidate the affected query prefixes (bursts coalesced
  over 750 ms); pages that show time series also poll every 30 s as a fallback.
- **No hardcoded data**: every number, chart and list comes from an API call; empty, loading (skeleton) and error
  states (problem+json `detail` + correlation id + retry) are rendered explicitly.
- **Permissions**: controls the user lacks are hidden or disabled (`can(...)` from `/auth/me`); the backend enforces
  every permission independently.
- **Tokens**: the 15-minute access token is kept in memory only; the refresh token in `sessionStorage` (survives a
  reload, not a closed tab). The WebSocket authenticates with its first frame, so tokens never appear in URLs or logs.
- **Live logs**: the explorer streams `log.ingested` events matching the current filters on top of the paged search
  (bounded buffer of 500 lines).
- **Untrusted content** (log lines, analysis text, document snippets) is rendered as text, never as HTML.

## Pages

| Page | Data |
|---|---|
| Overview | metrics summary, incident stats (MTTD/MTTR), agent usage, log volume, per-service error rate, active incidents, topology |
| Live logs | `/logs` search (cursor paging) + `logs` channel |
| Services | services, per-metric time series, topology, fault injection (`demo:faults`) |
| Incidents / Incident detail | search, manual report, lifecycle transitions, AI analysis, timeline + comments, evidence, approvals, reports (Markdown/PDF), agent runs |
| Approval center | pending / approved / all approvals with approve and reject dialogs |
| Agent runs | runs with status filter and the step-by-step execution timeline |
| Knowledge base | documents (upload, replace, re-index, delete, GitHub import), search and grounded ask |
| MCP tools | tool registry with access, scope and approval guards; recent calls from the audit trail |
| Audit log | filtered audit trail (`audit:read`) |
| Settings | AI provider (read-only + connection test), detection rules, notification channels, users |
