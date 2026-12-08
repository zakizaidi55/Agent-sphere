import { AgentDetailPage } from '@/pages/AgentDetailPage'
import { AgentFormPage } from '@/pages/AgentFormPage'
import { AgentListPage } from '@/pages/AgentListPage'
import { ExecutionDetailPage } from '@/pages/ExecutionDetailPage'
import { ExecutionMonitoringPage } from '@/pages/ExecutionMonitoringPage'
import { WorkflowEditorPage } from '@/pages/WorkflowEditorPage'
import { WorkflowListPage } from '@/pages/WorkflowListPage'
import { Navigate, Route, Routes } from 'react-router-dom'

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/workflows" replace />} />
      <Route path="/workflows" element={<WorkflowListPage />} />
      <Route path="/workflows/:workflowId" element={<WorkflowEditorPage />} />
      <Route path="/executions" element={<ExecutionMonitoringPage />} />
      <Route path="/executions/:executionId" element={<ExecutionDetailPage />} />
      <Route path="/agents" element={<AgentListPage />} />
      <Route path="/agents/new" element={<AgentFormPage />} />
      <Route path="/agents/:agentId" element={<AgentDetailPage />} />
    </Routes>
  )
}
