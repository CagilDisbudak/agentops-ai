import { lazy, Suspense } from "react";
import { createBrowserRouter, Navigate, Outlet, RouterProvider, useLocation } from "react-router";

import { useAuth } from "@/auth/AuthContext";
import { AppShell } from "@/components/layout/AppShell";
import { Spinner } from "@/components/ui";
import { LoginPage } from "@/pages/LoginPage";

const OverviewPage = lazy(() => import("@/pages/OverviewPage"));
const LogExplorerPage = lazy(() => import("@/pages/LogExplorerPage"));
const ServicesPage = lazy(() => import("@/pages/ServicesPage"));
const IncidentsPage = lazy(() => import("@/pages/IncidentsPage"));
const IncidentDetailPage = lazy(() => import("@/pages/IncidentDetailPage"));
const AgentRunsPage = lazy(() => import("@/pages/AgentRunsPage"));
const KnowledgeBasePage = lazy(() => import("@/pages/KnowledgeBasePage"));
const McpToolsPage = lazy(() => import("@/pages/McpToolsPage"));
const ApprovalCenterPage = lazy(() => import("@/pages/ApprovalCenterPage"));
const AuditLogPage = lazy(() => import("@/pages/AuditLogPage"));
const SettingsPage = lazy(() => import("@/pages/SettingsPage"));
const NotFoundPage = lazy(() => import("@/pages/NotFoundPage"));

function RequireAuth() {
  const { status } = useAuth();
  const location = useLocation();
  if (status === "loading") return <Spinner label="Restoring session" />;
  if (status === "anonymous") return <Navigate to="/login" replace state={{ from: location.pathname }} />;
  return (
    <AppShell>
      <Suspense fallback={<Spinner />}>
        <Outlet />
      </Suspense>
    </AppShell>
  );
}

export const routes = [
  { path: "/login", element: <LoginPage /> },
  {
    element: <RequireAuth />,
    children: [
      { index: true, element: <OverviewPage /> },
      { path: "logs", element: <LogExplorerPage /> },
      { path: "services", element: <ServicesPage /> },
      { path: "incidents", element: <IncidentsPage /> },
      { path: "incidents/:ref", element: <IncidentDetailPage /> },
      { path: "agent", element: <AgentRunsPage /> },
      { path: "agent/:runId", element: <AgentRunsPage /> },
      { path: "knowledge", element: <KnowledgeBasePage /> },
      { path: "mcp", element: <McpToolsPage /> },
      { path: "approvals", element: <ApprovalCenterPage /> },
      { path: "audit", element: <AuditLogPage /> },
      { path: "settings", element: <SettingsPage /> },
      { path: "*", element: <NotFoundPage /> },
    ],
  },
];

const router = createBrowserRouter(routes);

export function App() {
  return <RouterProvider router={router} />;
}
