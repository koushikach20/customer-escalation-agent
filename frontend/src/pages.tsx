import { Link } from 'react-router-dom'
import { PageHeader } from './components/ui'

export { OverviewPage } from './workspace/Overview'
export { HistoryPage } from './workspace/History'
export { AuditPage } from './workspace/AuditExplorer'

export function NotFoundPage() {
  return <><PageHeader title="Page not found" description="Choose a page from the workspace navigation." />
    <Link className="button" to="/">Back to overview</Link></>
}
