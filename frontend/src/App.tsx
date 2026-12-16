import { Route, Routes } from 'react-router-dom'
import { EvaluationPage } from './evaluation/EvaluationPage'
import { Shell } from './components/Shell'
import { AuditPage, HistoryPage, NotFoundPage, OverviewPage } from './pages'
import { ApprovalsPage } from './workflow/Approvals'
import { NewRequestPage, ScenariosPage } from './workflow/NewRequest'
import { RequestPage } from './workflow/Request'

export function App() {
  return <Routes>
    <Route element={<Shell />}>
      <Route index element={<OverviewPage />} />
      <Route path="requests" element={<HistoryPage />} />
      <Route path="requests/new" element={<NewRequestPage />} />
      <Route path="requests/:requestId" element={<RequestPage />} />
      <Route path="requests/id/:requestId" element={<RequestPage />} />
      <Route path="approvals" element={<ApprovalsPage />} />
      <Route path="audit" element={<AuditPage />} />
      <Route path="evaluation" element={<EvaluationPage />} />
      <Route path="scenarios" element={<ScenariosPage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Route>
  </Routes>
}
