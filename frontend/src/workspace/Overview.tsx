import { Link } from 'react-router-dom'
import { useApprovals, useWorkspaceTraces } from '../api/queries'
import { DataTable, EmptyState, ErrorState, LoadingState, MetricCard, PageHeader, Button, SectionCard } from '../components/ui'
import type { ApprovalRequest } from '../api/contracts'
import { label, requestLink, Timestamp, errorText } from '../workflow/workspace'
import { decisions, receiptCounts, useRequestRows } from './data'
import { RequestTable } from './History'

function observed(value: number, incomplete: boolean, loading: boolean) {
  if (!incomplete) return value
  if (value) return `≥ ${value}`
  return loading ? 'Loading…' : 'Unavailable'
}

export function OverviewPage() {
  const rows = useRequestRows()
  const known = rows.flatMap(row => row.query.data ? [row.query.data] : [])
  const traces = useWorkspaceTraces(known.map(request => request.request_id))
  const queue = useApprovals()
  const sources = known.flatMap((request, index) => traces[index].data ? [{ request, trace: traces[index].data }] : [])
  const receipt = receiptCounts(sources)
  const requestReads = rows.map(row => row.query)
  const requestLoading = requestReads.some(query => query.isPending)
  const traceLoading = requestLoading || traces.some(query => query.isPending)
  const refreshing = [...requestReads, ...traces, queue].some(query => query.isFetching)
  const requestIncomplete = known.length < rows.length || requestReads.some(query => query.isError)
  const traceIncomplete = sources.length < rows.length || requestIncomplete || traces.some(query => query.isError)
  const cached = [...requestReads, ...traces, queue].some(query => query.data && (query.isError || query.isStale))
  const resolved = known.flatMap(request => request.resolution ? [request.resolution.decision] : [])

  async function refresh() {
    await Promise.all([...requestReads.map(query => query.refetch()), queue.refetch()])
    await Promise.all(traces.map(query => query.refetch()))
  }

  return <>
    <PageHeader title="Overview" description="Monitor customer requests, human review and execution evidence."
      action={<div className="workflow-actions">
        <Button onClick={() => void refresh()} disabled={refreshing}>Refresh dashboard</Button>
        <Link className="button primary" to="/requests/new">Open request form</Link>
      </div>} />
    {refreshing && <p role="status" className="muted">Refreshing dashboard data…</p>}
    {cached && <p className="notice" role="status">Cached data is visible. Refresh to check for newer records.</p>}
    <SectionCard title="Browser-local workspace">
      <Link className="text-link" to="/evaluation">View recorded benchmark and reliability results</Link>
      <p className="muted">Lookup coverage {known.length} of {rows.length} indexed requests. Completed and escalated are workflow states. Needs information is a resolution decision and may overlap with completed.</p>
      {requestIncomplete && !requestLoading && <p className="notice">Request lookups are incomplete. Counts show observed results only.</p>}
      <div className="metric-grid">
        <MetricCard label="Known workspace requests" value={rows.length} />
        <MetricCard label="Completed requests" value={observed(known.filter(item => item.status === 'completed').length, requestIncomplete, requestLoading)} />
        <MetricCard label="Escalated requests" value={observed(known.filter(item => item.status === 'escalated').length, requestIncomplete, requestLoading)} />
        <MetricCard label="Needs information" value={observed(resolved.filter(decision => decision === 'needs_info').length, requestIncomplete, requestLoading)} />
      </div>
      {resolved.length >= 2 && <div className="outcomes">
        <h3>Resolution outcomes</h3>
        <p className="muted">Decisions from {resolved.length} returned workspace resolutions.</p>
        {Object.entries(decisions).map(([decision, title]) => {
          const count = resolved.filter(value => value === decision).length
          return <label className="outcome-row" key={decision}><span>{title}</span>
            <meter min={0} max={resolved.length} value={count} aria-label={title} />
            <span>{count} of {resolved.length}</span>
          </label>
        })}
      </div>}
    </SectionCard>
    <SectionCard title="Confirmed workspace receipts">
      <p className="muted">Audit coverage {sources.length} of {rows.length} indexed requests. Mock queueing and sending are separate outcomes.</p>
      {traceIncomplete && !traceLoading && <p className="notice">Audit coverage is incomplete. Receipt totals may be higher.</p>}
      <div className="metric-grid">
        <MetricCard label="Successful refunds" value={observed(receipt.refunds, traceIncomplete, traceLoading)} />
        <MetricCard label="Mock emails queued" value={observed(receipt.queued, traceIncomplete, traceLoading)} />
        <MetricCard label="Mock emails sent" value={observed(receipt.sent, traceIncomplete, traceLoading)} />
        <MetricCard label="Confirmed escalation tickets" value={observed(receipt.tickets, traceIncomplete, traceLoading)} />
        {receipt.failed > 0 && <MetricCard label="Confirmed mock email failures" value={observed(receipt.failed, traceIncomplete, traceLoading)} />}
      </div>
      {rows.length > 0 && !traceIncomplete && Object.values(receipt).every(count => count === 0)
        && <p className="muted">No confirmed execution receipts in the retrieved workspace audits.</p>}
    </SectionCard>
    <SectionCard title="Pending reviews · backend queue">
      <p className="muted">All pending approvals returned by FastAPI, including requests outside this browser’s workspace.</p>
      {queue.isPending && <LoadingState message="Loading pending reviews…" />}
      {queue.isError && <ErrorState message={errorText(queue.error)} />}
      {queue.data && <>
        <p className="section-count">{queue.data.length} {queue.isError || queue.isStale ? 'cached ' : ''}pending approvals</p>
        {queue.data.length ? <DataTable<ApprovalRequest> caption="Backend pending reviews" rows={queue.data.slice(0, 5)}
          rowKey={row => row.approval_id} columns={[
            { title: 'Request ID', render: row => <Link className="text-link technical" to={requestLink(row.request_id)}>{row.request_id}</Link> },
            { title: 'Required role', render: row => label(row.required_role) },
            { title: 'Expiry', render: row => <Timestamp value={row.expires_at} /> },
          ]} /> : <p className="muted">The latest available queue is empty.</p>}
        <Link className="text-link" to="/approvals">Open approval queue</Link>
      </>}
    </SectionCard>
    <SectionCard title="Recent workspace requests">
      {rows.length ? <><RequestTable rows={rows.slice(0, 6)} caption="Recent workspace requests" />
        <Link className="text-link" to="/requests">View request history</Link></>
        : <EmptyState title="No workspace requests yet">Submit a synthetic request or open an existing ID from Request history.</EmptyState>}
    </SectionCard>
  </>
}
