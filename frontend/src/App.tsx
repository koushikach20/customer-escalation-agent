import { Route, Routes } from 'react-router-dom'
import { Shell } from './components/Shell'
import { ApprovalsPage, AuditPage, HistoryPage, NewRequestPage, NotFoundPage, OverviewPage, RequestPage, ScenariosPage } from './pages'

export function App() {
  return <Routes>
    <Route element={<Shell />}>
      <Route index element={<OverviewPage />} />
      <Route path="requests" element={<HistoryPage />} />
      <Route path="requests/new" element={<NewRequestPage />} />
      <Route path="requests/:requestId" element={<RequestPage />} />
      <Route path="approvals" element={<ApprovalsPage />} />
      <Route path="audit" element={<AuditPage />} />
      <Route path="scenarios" element={<ScenariosPage />} />
      <Route path="*" element={<NotFoundPage />} />
    </Route>
  </Routes>
}
