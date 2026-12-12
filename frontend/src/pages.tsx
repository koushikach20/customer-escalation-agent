import { Activity, ArrowRight, ClipboardList, ShieldCheck } from 'lucide-react'
import { useState, type ReactNode } from 'react'
import { Link, useParams } from 'react-router-dom'
import type { DemoRole } from './api/contracts'
import { EmptyState, PageHeader, SectionCard } from './components/ui'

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
        <p>Review the workspace for request intake, policy citations and evidence. Submission is planned for P9.2.</p></div>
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

function FoundationPage({ title, description, section, message, action }: {
  title: string; description: string; section: string; message: string; action?: ReactNode
}) {
  return <>
    <PageHeader title={title} description={description} action={action} />
    <SectionCard title={section}><EmptyState title="Available in a later checkpoint">{message}</EmptyState></SectionCard>
  </>
}

export function NewRequestPage() {
  return <FoundationPage title="New request" description="Submit a refund or escalation request in plain language."
    section="Request submission" message="Submission and the resolution evidence panel are planned for P9.2." />
}

export function HistoryPage() {
  return <FoundationPage title="Request history" description="Revisit requests from this browser workspace."
    section="Local workspace history" message="The browser-local request index is planned for P9.4. The API supports lookup by request ID." />
}

export function RequestPage() {
  const { requestId } = useParams()
  return <FoundationPage title="Request detail" description={`Request ID: ${requestId ?? 'unavailable'}`}
    section="Resolution and evidence" message="Request lookup and evidence rendering are planned for P9.2." />
}

export function ApprovalsPage() {
  const [role, setRole] = useState<DemoRole>('support_agent')
  return <FoundationPage title="Approvals" description="Review proposed actions before refund or email execution."
    section="Approval queue" message="Queue and decision controls are planned for P9.3."
    action={<label className="field">Demo reviewer role
      <select value={role} onChange={event => setRole(event.target.value === 'manager' ? 'manager' : 'support_agent')}>
        <option value="support_agent">Support agent</option><option value="manager">Manager</option>
      </select>
    </label>} />
}

export function AuditPage() {
  return <FoundationPage title="Audit explorer" description="Inspect workflow events in persistence order."
    section="Request trace" message="Trace lookup and receipt inspection are planned for P9.4." />
}

export function ScenariosPage() {
  return <FoundationPage title="Demo scenarios" description="Use synthetic cases to demonstrate the resolution workflow."
    section="Scenario library" message="S4 duplicate charge and S5 legal threat are the first demonstrations planned. S1 has variable live grounding results." />
}

export function NotFoundPage() {
  return <><PageHeader title="Page not found" description="Choose a page from the workspace navigation." />
    <Link className="button" to="/">Back to overview</Link></>
}
