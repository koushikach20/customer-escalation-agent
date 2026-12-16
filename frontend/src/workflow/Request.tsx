import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import type { Resolution } from '../api/contracts'
import { useRequest, useTrace } from '../api/queries'
import { Badge, Button, ErrorState, LoadingState, PageHeader, SectionCard } from '../components/ui'
import { ApprovalReview } from './Approvals'
import { AuditTimeline, Evidence, ExecutionPanel, ProposedActions, Verification } from './Evidence'
import { errorText, label, money, rememberRequest, validId, type Submission } from './workspace'

const decisions: Record<Resolution['decision'], string> = {
  eligible: 'Eligible', not_eligible: 'Ineligible', needs_info: 'Needs information', escalate: 'Escalate',
}

function ResolutionSummary({ resolution }: { resolution: Resolution }) {
  return <SectionCard title="Resolution">
    <div className="workflow-form">
      <div className="workflow-actions">
        <Badge tone={resolution.decision === 'escalate' ? 'warning' : 'neutral'}>{decisions[resolution.decision]}</Badge>
        {resolution.decision === 'eligible' && resolution.amount != null && <span>Recommended refund</span>}
        <strong className="resolution-amount">{resolution.amount == null ? 'No recommended amount' : money(resolution.amount, resolution.currency)}</strong>
      </div>
      <dl className="facts">
        <div><dt>Resolved intent</dt><dd>{label(resolution.intent)}</dd></div>
        <div><dt>Intent confidence</dt><dd>{typeof resolution.confidence === 'number' ? new Intl.NumberFormat(undefined, { style: 'percent', maximumFractionDigits: 1 }).format(resolution.confidence) : 'Unavailable'}</dd></div>
        <div><dt>Requires approval</dt><dd>{resolution.requires_approval ? 'Yes' : 'No'}</dd></div>
      </dl>
      <div><h3>Reasoning</h3><p className="message-copy">{resolution.reasoning}</p></div>
      {Boolean(resolution.missing_info?.length) && <div><h3>Missing information</h3><ul className="plain-list">
        {resolution.missing_info.map(item => <li key={item}>{label(item)}</li>)}</ul></div>}
      {Boolean(resolution.escalation_reasons?.length) && <div><h3>Escalation reasons</h3><ul className="plain-list">
        {resolution.escalation_reasons.map(item => <li key={item}>{label(item)}</li>)}</ul>
        {resolution.escalation_reasons.includes('ungrounded_output') && <p>The proposed resolution could not be sufficiently verified.</p>}
        {resolution.escalation_reasons.includes('tool_failure') && <p>Review the audit for the recorded failure and any execution evidence.</p>}
      </div>}
    </div>
  </SectionCard>
}

export function RequestPage() {
  const { requestId } = useParams()
  if (!requestId || !validId.test(requestId)) return <ErrorState message="Invalid request identifier." />
  return <RequestWorkspace key={requestId} id={requestId} />
}

function RequestWorkspace({ id }: { id: string }) {
  const cache = useQueryClient()
  const request = useRequest(id)
  const trace = useTrace(id, request.isSuccess)
  const [blocked, setBlocked] = useState(false)
  const submission = cache.getQueryData<Submission>(['submission', id])
  const events = trace.data?.filter(event => event.request_id === id) ?? []
  const current = request.data?.request_id === id ? request.data : undefined
  useEffect(() => {
    if (request.isSuccess && current) rememberRequest(id)
  }, [current, id, request.isSuccess])
  const lastResponse = [...events].reverse().find(event => event.type === 'response_returned')?.payload
  const auditStatus = lastResponse?.status ?? (lastResponse?.decision === 'escalate' ? 'escalated' : undefined)
  const diverged = Boolean(current && auditStatus && auditStatus !== current.status)

  async function refresh() {
    const latest = await request.refetch()
    if (latest.isSuccess) {
      const audit = await trace.refetch()
      if (audit.isSuccess) setBlocked(false)
    }
    void cache.invalidateQueries({ queryKey: ['approvals'] })
  }

  function afterDecision(requireRefresh: boolean) {
    setBlocked(requireRefresh)
    void cache.invalidateQueries({ queryKey: ['approvals'] })
    if (!requireRefresh) {
      void cache.invalidateQueries({ queryKey: ['request', id] })
      void cache.invalidateQueries({ queryKey: ['trace', id] })
    }
  }

  return <>
    <PageHeader title="Request detail" description={`Request ID: ${id}`}
      action={<Button disabled={request.isFetching || trace.isFetching} onClick={() => void refresh()}>Refresh request</Button>} />
    {request.isPending && <LoadingState message="Loading the saved request…" />}
    {request.isError && <ErrorState message={errorText(request.error)} />}
    {!request.isPending && !request.isError && !current && <ErrorState message="The API returned a different request identifier." />}
    {current && <>
      <div className="workflow-actions"><span>Workflow status</span>
        <Badge tone={current.status === 'failed' ? 'danger' : current.status === 'pending_approval' || current.status === 'escalated' ? 'warning' : 'neutral'}>
          {label(current.status)}
        </Badge>
      </div>
      {current.approval && <p className="muted">{{
        pending: 'Awaiting authorization · ' + label(current.approval.required_role),
        approved: 'Approval accepted · See execution receipts below.',
        edited: 'Edited proposal accepted · See execution receipts below.',
        rejected: 'Approval rejected · No actions authorized by this decision.',
        expired: 'Approval expired',
      }[current.approval.status]}</p>}
      <nav aria-label="Request sections" className="workflow-actions section-jump">
        {current.approval && <a className="text-link" href="#human-approval">Human approval</a>}
        <a className="text-link" href="#execution-evidence">Execution evidence</a>
        {trace.isSuccess && <a className="text-link" href="#audit-timeline">Audit timeline</a>}
        <Link className="text-link" to={`/audit?request=${id}`}>Open audit explorer</Link>
      </nav>
      {current.error && <ErrorState message={current.error} />}
      {events.some(event => event.type === 'escalated' && event.payload.node === 'hard_rule_check'
        && Array.isArray(event.payload.reasons) && event.payload.reasons.length > 0) &&
        <p className="notice">Mandatory risk escalation recorded by the workflow.</p>}
      {diverged && <p className="notice">The audit and request status differ. Refresh before reviewing the proposal.</p>}
      {submission && <SectionCard title="Original submission · current browser session">
        {typeof submission.customer_id === 'string' && <p>Customer ID {submission.customer_id}</p>}
        <p className="message-copy">{submission.text}</p>
      </SectionCard>}
      <div className="workflow-grid">
        {current.resolution && <ResolutionSummary resolution={current.resolution} />}
        <Verification request={current} trace={events} />
      </div>
      {current.resolution && <Evidence resolution={current.resolution} trace={events} />}
      {current.resolution && <ProposedActions resolution={current.resolution} open={current.approval?.status === 'pending'} />}
      <ApprovalReview key={current.approval?.approval_id ?? 'none'} request={current}
        blocked={blocked || diverged || request.isError || trace.isError || trace.isFetching || request.isFetching} onSettled={afterDecision} />
      <ExecutionPanel request={current} trace={events} available={trace.data !== undefined} />
    </>}
    {current && (trace.isPending ? <LoadingState message="Loading the audit trace…" />
      : trace.isError ? <ErrorState message={errorText(trace.error)} />
      : <AuditTimeline trace={events} request={current} />)}
  </>
}
