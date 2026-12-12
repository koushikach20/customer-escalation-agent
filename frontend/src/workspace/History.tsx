import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Badge, Button, DataTable, EmptyState, Field, PageHeader, SectionCard } from '../components/ui'
import { RequestLookup } from '../workflow/NewRequest'
import { errorText, label, money, requestLink, Timestamp } from '../workflow/workspace'
import { decisions, useRequestRows, type RequestRow } from './data'

export function RequestTable({ rows, caption }: { rows: RequestRow[]; caption: string }) {
  return <DataTable caption={caption} rows={rows} rowKey={row => row.id} columns={[
    { title: 'Request ID', render: row => <Link className="text-link technical" to={requestLink(row.id)}>{row.id}</Link> },
    { title: 'Indexed (UTC)', render: row => <Timestamp value={row.at} /> },
    { title: 'Intent', render: ({ query }) => query.data?.resolution ? label(query.data.resolution.intent) : '—' },
    { title: 'Decision', render: ({ query }) => query.data?.resolution ? decisions[query.data.resolution.decision] : '—' },
    { title: 'Workflow status', render: ({ query }) => <div>
      {query.data && <Badge tone={query.data.status === 'failed' ? 'danger' : query.data.status === 'escalated' || query.data.status === 'pending_approval' ? 'warning' : 'neutral'}>
        {label(query.data.status)}
      </Badge>}
      {query.isError ? <p className="muted">{query.data ? 'Cached · ' : ''}{errorText(query.error)}</p>
        : query.isPending ? <span>Loading…</span> : null}
    </div> },
    { title: 'Recommended amount', render: ({ query }) => query.data?.resolution?.amount == null
      ? '—' : money(query.data.resolution.amount, query.data.resolution.currency) },
    { title: 'Approval', render: ({ query }) => query.data?.approval?.status ?? '—' },
  ]} />
}

export function HistoryPage() {
  const rows = useRequestRows()
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const needle = search.trim().toLowerCase()
  const visible = rows.filter(({ id, query }) => {
    const { data } = query
    return (!status || data?.status === status) && [
      id, data?.resolution?.intent, data?.resolution && decisions[data.resolution.decision], data?.approval?.status,
    ].some(value => value?.toLowerCase().includes(needle))
  })
  return <>
    <PageHeader title="Request history" description="Browser-local IDs with workflow details from FastAPI."
      action={<Button disabled={!rows.length || rows.some(row => row.query.isFetching)}
        onClick={() => rows.forEach(row => { void row.query.refetch() })}>Refresh history</Button>} />
    <SectionCard title="Browser-local workspace history">
      {rows.length ? <>
        <div className="workspace-filters">
          <Field id="history-search" label="Search request ID, intent, decision or approval" value={search}
            onChange={event => setSearch(event.target.value)} />
          <label className="field fit">Workflow status
            <select value={status} onChange={event => setStatus(event.target.value)}>
              <option value="">All statuses</option>
              {['pending_approval', 'completed', 'escalated', 'failed'].map(value =>
                <option key={value} value={value}>{label(value)}</option>)}
            </select>
          </label>
        </div>
        {rows.some(row => row.query.isPending) && <p role="status">Loading request details. Filters may change as lookups finish.</p>}
        {rows.some(row => row.query.isError) && <p className="notice" role="status">Some request details could not be refreshed. Cached values are labeled in the table.</p>}
        {visible.length ? <RequestTable rows={visible} caption="Browser-local request history" />
          : <EmptyState title="No matching requests">Change the local search or workflow filter.</EmptyState>}
      </> : <EmptyState title="No saved request IDs">Submit a request or open an existing request ID to start your workspace history.</EmptyState>}
    </SectionCard>
    <RequestLookup />
  </>
}
