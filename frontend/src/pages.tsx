import { Activity, ArrowRight, ClipboardList, ShieldCheck } from 'lucide-react'
import { Link } from 'react-router-dom'
import { EmptyState, PageHeader, SectionCard } from './components/ui'
import { RequestLookup } from './workflow/NewRequest'
import { localRequests, Timestamp } from './workflow/workspace'

const shortcuts = [
  { path: '/requests', title: 'Request history', detail: 'Open requests from the local workspace by their saved IDs.', icon: ClipboardList },
  { path: '/approvals', title: 'Approval queue', detail: 'Review actions that require an authorized decision.', icon: ShieldCheck },
  { path: '/audit', title: 'Audit explorer', detail: 'Inspect the ordered trace and execution receipts for a request.', icon: Activity },
]

export function OverviewPage() {
  return <>
    <PageHeader title="Overview" description="Review customer requests, approval decisions and execution evidence in one workspace." />
    <section className="overview-feature">
      <div><h2>Resolution workspace</h2>
        <p>Submit a synthetic request and review its resolution, evidence and audit trail.</p></div>
      <Link className="button primary" to="/requests/new">Open workspace <ArrowRight size={16} aria-hidden /></Link>
    </section>
    <div className="shortcuts">
      {shortcuts.map(({ path, title, detail, icon: Icon }) => <Link key={path} className="card shortcut" to={path}>
        <span className="shortcut-icon"><Icon size={20} aria-hidden /></span>
        <h2>{title}</h2><p>{detail}</p><ArrowRight className="shortcut-arrow" size={17} aria-hidden />
      </Link>)}
    </div>
    <SectionCard title="Workspace activity">
      <EmptyState title="Activity summary unavailable">The API provides individual request records and approval queues.</EmptyState>
    </SectionCard>
  </>
}

export function HistoryPage() {
  const records = localRequests()
  return <>
    <PageHeader title="Request history" description="Browse identifiers saved by this browser. Current workflow status comes from the API." />
    <SectionCard title="Browser-local workspace history">
      {records.length ? <ul className="evidence-list">{records.map(item =>
        <li key={item.id}><Link className="text-link technical" to={`/requests/${item.id}`}>{item.id}</Link>
          <p>First submission attempt <Timestamp value={item.at} /></p></li>,
      )}</ul> : <EmptyState title="No saved request IDs">Requests submitted in this browser appear here.</EmptyState>}
    </SectionCard>
    <RequestLookup />
  </>
}

export function AuditPage() {
  return <>
    <PageHeader title="Audit explorer" description="Open a request to inspect its ordered audit events." />
    <RequestLookup />
  </>
}

export function NotFoundPage() {
  return <><PageHeader title="Page not found" description="Choose a page from the workspace navigation." />
    <Link className="button" to="/">Back to overview</Link></>
}
