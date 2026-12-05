# Frontend Structure

React 18 + TypeScript + Vite, Tailwind CSS, shadcn/ui (Radix primitives), Recharts, TanStack Query, React Router. Dark mode is the default theme.

```text
frontend/
├── index.html
├── vite.config.ts            # /api and /ws proxied to the gateway in dev
├── tailwind.config.ts
├── components.json           # shadcn/ui config
└── src/
    ├── main.tsx              # QueryClient, Router, ThemeProvider, AuthProvider
    ├── routes.tsx            # route table + RequireAuth / RequirePermission guards
    ├── api/
    │   ├── client.ts         # fetch wrapper: base URL, auth header, refresh-on-401, problem+json errors
    │   ├── types.ts          # DTOs mirroring backend schemas
    │   └── endpoints/        # auth.ts, incidents.ts, logs.ts, services.ts, agent.ts, knowledge.ts, mcp.ts, approvals.ts, audit.ts, notifications.ts, demo.ts
    ├── hooks/
    │   ├── useAuth.ts
    │   ├── useWebSocket.ts   # single shared socket, channel subscriptions, reconnect with backoff
    │   └── queries/          # TanStack Query hooks per domain (query keys centralised)
    ├── components/
    │   ├── ui/               # shadcn/ui generated primitives
    │   ├── layout/           # AppShell, Sidebar, Topbar, NotificationBell
    │   ├── charts/           # TimeSeriesChart, SparkCard, TokenUsageChart
    │   ├── incidents/        # SeverityBadge, StatusBadge, IncidentTable, Timeline, EvidenceList, RcaCard
    │   ├── logs/             # LogTable (virtualised), LogFilters, LogLevelBadge
    │   ├── services/         # ServiceCard, DependencyGraph (SVG force layout), FaultPanel
    │   ├── agent/            # ExecutionTimeline, StepDetail, TokenMeter
    │   ├── approvals/        # ApprovalCard, DecisionDialog
    │   └── common/           # DataTable, EmptyState, ErrorState, LoadingSkeleton, ConfirmDialog
    ├── pages/
    │   ├── LoginPage.tsx
    │   ├── OverviewPage.tsx         # KPIs, charts, active incidents, topology
    │   ├── LogExplorerPage.tsx      # live tail + search
    │   ├── ServicesPage.tsx         # health, metrics, fault simulation
    │   ├── IncidentsPage.tsx
    │   ├── IncidentDetailPage.tsx   # summary, RCA, evidence, timeline, report export
    │   ├── AgentTimelinePage.tsx    # runs list + step-by-step execution
    │   ├── KnowledgeBasePage.tsx    # upload, list, reindex, delete, search playground
    │   ├── McpToolsPage.tsx         # tool registry + recent calls
    │   ├── ApprovalCenterPage.tsx
    │   ├── AuditLogPage.tsx
    │   └── SettingsPage.tsx         # LLM provider, rules, notification channels, users
    └── lib/                  # format.ts (durations, bytes), permissions.ts, utils.ts (cn)
```

## Conventions

- All server state via TanStack Query; WebSocket events invalidate or patch the relevant query caches (e.g. `incident.status_changed` → `['incidents']`, `['incident', id]`).
- Every page handles loading (skeletons), empty and error states (problem+json `detail` shown to the user).
- UI controls that require a permission are hidden or disabled with a tooltip; the backend still enforces RBAC.
- No hardcoded dashboard data: every number comes from an API call.
