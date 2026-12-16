import { useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { useTrace } from '../api/queries'
import { Button, EmptyState, ErrorState, Field, LoadingState, PageHeader, SectionCard } from '../components/ui'
import { AuditTimeline } from '../workflow/Evidence'
import { errorText, label, localRequests, requestLink, validId } from '../workflow/workspace'

export function AuditPage() {
  const [params, setParams] = useSearchParams()
  const selected = params.get('request') ?? ''
  function select(id: string) {
    setParams(id ? { request: id } : {})
  }
  return <AuditSelection key={selected} selected={selected} select={select} />
}

function AuditSelection({ selected, select }: { selected: string; select: (id: string) => void }) {
  const [input, setInput] = useState(selected)
  const [filter, setFilter] = useState('')
  const valid = validId.test(selected)
  const trace = useTrace(valid ? selected : '')
  const records = localRequests()
  const events = trace.data?.filter(event => event.request_id === selected) ?? []
  const types = [...new Set(events.map(event => event.type))].sort()
  const visible = filter ? events.filter(event => event.type === filter) : events

  return <>
    <PageHeader title="Audit explorer" description="Inspect persisted request events in backend order. Timestamps are shown in UTC."
      action={valid && <Button disabled={trace.isFetching} onClick={() => void trace.refetch()}>Refresh trace</Button>} />
    <SectionCard title="Find a request trace">
      <div className="workspace-filters">
        <label className="field">Known workspace request
          <select value={records.some(item => item.id === selected) ? selected : ''} onChange={event => select(event.target.value)}>
            <option value="">Choose an indexed request</option>
            {records.map(item => <option key={item.id} value={item.id}>{item.id}</option>)}
          </select>
        </label>
        <form className="audit-manual" onSubmit={event => {
          event.preventDefault()
          if (validId.test(input.trim())) select(input.trim())
        }}>
          <Field id="audit-request" label="Request ID" value={input} onChange={event => setInput(event.target.value)} />
          <Button type="submit" disabled={!validId.test(input.trim())}>Load trace</Button>
        </form>
      </div>
      {valid && <Link className="text-link technical" to={requestLink(selected)}>Open request {selected}</Link>}
    </SectionCard>
    {selected && !valid && <ErrorState message="Invalid request identifier." />}
    {!selected && <EmptyState title="No request selected">Choose a saved ID or enter an existing request ID.</EmptyState>}
    {valid && trace.isPending && <LoadingState message="Loading audit trace…" />}
    {valid && trace.isError && <ErrorState message={errorText(trace.error)} />}
    {valid && trace.data && <>
      <label className="field fit">Event type
        <select value={filter} onChange={event => setFilter(event.target.value)}>
          <option value="">All event types</option>
          {types.map(type => <option key={type} value={type}>{label(type)}</option>)}
        </select>
      </label>
      <p className="muted">{visible.length} of {events.length} events{trace.isError ? ' · Cached trace' : ''}</p>
      {events.length && !visible.length ? <EmptyState title="No matching events">Change the event type filter.</EmptyState>
        : <AuditTimeline trace={visible} all={events} />}
    </>}
  </>
}
