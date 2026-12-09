import { RequireAuth } from '@/app/RequireAuth'
import { WorkspaceGate } from '@/app/WorkspaceGate'
import { AppShell } from '@/components/shell/AppShell'
import { Toaster } from '@/components/ui/toaster'
import { AgentDetailPage } from '@/pages/AgentDetailPage'
import { AgentFormPage } from '@/pages/AgentFormPage'
import { AgentListPage } from '@/pages/AgentListPage'
import { ApprovalDetailPage } from '@/pages/ApprovalDetailPage'
import { ApprovalInboxPage } from '@/pages/ApprovalInboxPage'
import { AuditLogsPage, SettingsPage, TeamPage } from '@/pages/WorkspaceAdminPages'
import { AutomationDetailPage } from '@/pages/AutomationDetailPage'
import { AutomationPage } from '@/pages/AutomationPage'
import { DashboardPage } from '@/pages/DashboardPage'
import { ExecutionDetailPage } from '@/pages/ExecutionDetailPage'
import { ExecutionMonitoringPage } from '@/pages/ExecutionMonitoringPage'
import { KnowledgeDetailPage } from '@/pages/KnowledgeDetailPage'
import { KnowledgePage } from '@/pages/KnowledgePage'
import { LoginPage, OnboardingPage, RegisterPage } from '@/pages/AuthPages'
import { OAuthCallbackPage } from '@/pages/OAuthCallbackPage'
import { PlansPage } from '@/pages/PlansPage'
import { ToolsPage } from '@/pages/ToolsPage'
import { UsagePage } from '@/pages/UsagePage'
import { WorkflowEditorPage } from '@/pages/WorkflowEditorPage'
import { WorkflowListPage } from '@/pages/WorkflowListPage'
import { Navigate, Route, Routes } from 'react-router-dom'

export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<><LoginPage /><Toaster /></>} />
      <Route path="/register" element={<><RegisterPage /><Toaster /></>} />

      <Route element={<RequireAuth />}>
        <Route path="/onboarding" element={<><OnboardingPage /><Toaster /></>} />
        <Route element={<WorkspaceGate />}>
          <Route element={<AppShell />}>
            <Route path="/" element={<Navigate to="/dashboard" replace />} />
            <Route path="/dashboard" element={<DashboardPage />} />

            <Route path="/agents" element={<AgentListPage />} />
            <Route path="/agents/new" element={<AgentFormPage />} />
            <Route path="/agents/:agentId" element={<AgentDetailPage />} />
            <Route path="/agents/:agentId/edit" element={<AgentFormPage />} />
            <Route path="/workflows" element={<WorkflowListPage />} />
            <Route path="/workflows/:workflowId" element={<WorkflowEditorPage />} />
            <Route path="/executions" element={<ExecutionMonitoringPage />} />
            <Route path="/executions/:executionId" element={<ExecutionDetailPage />} />

            <Route path="/automation" element={<AutomationPage />} />
            <Route path="/automation/:triggerId" element={<AutomationDetailPage />} />
            <Route path="/approvals" element={<ApprovalInboxPage />} />
            <Route path="/approvals/:approvalId" element={<ApprovalDetailPage />} />

            <Route path="/knowledge" element={<KnowledgePage />} />
            <Route path="/knowledge/:kbId" element={<KnowledgeDetailPage />} />
            <Route path="/integrations" element={<ToolsPage key="integrations" initialTab="connections" />} />
            <Route path="/integrations/oauth/callback" element={<OAuthCallbackPage />} />
            <Route path="/tools" element={<ToolsPage key="tools" initialTab="catalog" />} />

            <Route path="/team" element={<TeamPage />} />
            <Route path="/usage" element={<UsagePage />} />
            <Route path="/plans" element={<PlansPage />} />
            <Route path="/audit-logs" element={<AuditLogsPage />} />
            <Route path="/settings" element={<SettingsPage />} />
            <Route path="/workspace" element={<Navigate to="/settings" replace />} />
            <Route path="*" element={<NotFound />} />
          </Route>
        </Route>
      </Route>
    </Routes>
  )
}

function NotFound() {
  return (
    <div className="p-8 text-center">
      <h1 className="text-lg font-semibold">Page not found</h1>
      <p className="text-sm text-muted-foreground">The page you are looking for does not exist.</p>
      <a className="mt-2 inline-block text-sm underline" href="/dashboard">Back to the dashboard</a>
    </div>
  )
}
