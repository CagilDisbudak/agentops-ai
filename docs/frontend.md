# Frontend (dashboard)

React 19 + TypeScript (strict) + Vite 8, Tailwind CSS 4, TanStack Query 5, React Router 8, Recharts 3, lucide icons.
Dark theme only. Production: static build served by unprivileged nginx, which proxies `/api` and `/ws` to the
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
    │   ├── layout/AppShell   # sidebar (permission-aware), live indicator, notification bell, user menu
    │   ├── badges.tsx        # severity / status / risk / level badges
    │   ├── charts.tsx        # KpiCard, TimeSeriesChart, StackedBars
    │   ├── DependencyGraph   # layered SVG: callers left of their dependencies, colour = health
    │   └── ApprovalCard      # action, reasoning, impact, risk, evidence, approve / reject dialog
    ├── pages/                # Login, Overview, LogExplorer, Services, Incidents, IncidentDetail, AgentRuns,
    │                         # KnowledgeBase, McpTools, ApprovalCenter, AuditLog, Settings, NotFound
    ├── lib/                  # format, permissions, incident state machine, cn
    └── test/                 # vitest + Testing Library: client, socket, utilities, page flows against a fetch stub
```

## Language, theme and plain-language design

- **Languages:** English and Turkish (`src/i18n/en.ts`, `src/i18n/tr.ts`). Keys are typed: the Turkish catalog is a
  `Record<MessageKey, string>`, so a missing translation fails the type check. The language comes from
  `localStorage["agentops.lang"]`, else the browser language; the header and the sign-in page have a switch. Dates,
  numbers and durations follow the language (`lib/format.ts`). Text written by the platform's AI (analysis, reasoning)
  comes from the backend and is shown as written.
- **Themes:** light (default) and dark, switched with `data-theme` on `<html>` and stored in
  `localStorage["agentops.theme"]`. All colours are CSS variables in `index.css`; charts and the dependency graph use
  the same variables.
- **Plain language first:** `lib/narrative.ts` turns platform state into sentences — the incident stage
  (Detected → AI investigating → Your decision → Fixing → Resolved), what happens next and who has to act, confidence
  in words ("Very likely"), actions as sentences ("Restart payment-service"), risk with an explanation, and evidence
  kinds. Pages lead with a status sentence and a single primary action; technical detail (evidence IDs, timelines,
  charts, raw parameters) sits in collapsed sections (`Collapsible`, lazily rendered where it fetches data), and terms
  such as MTTR have an `InfoTip`.

## Visual system

- Brand gradient (indigo → cyan) on primary actions, the logo and "AI" surfaces (`.bg-brand`, `.text-gradient`,
  `.border-gradient` in `index.css`); soft background glows, a translucent header and sidebar (`.glass`), layered card
  shadows and a hover lift on clickable cards (`.lift`).
- Building blocks in `components/ui`: `StatusOrb` (pulsing status light), `RadialGauge`, `Sparkline`,
  `AnimatedNumber` (count-up), `IconTile`, a shimmering `Skeleton` and a `Stepper` that highlights the current stage.
- `components/CommandPalette.tsx`: ⌘K / Ctrl+K quick search over pages and incidents, fully keyboard driven.
- Motion is CSS only (no animation library) and is switched off under `prefers-reduced-motion`.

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
