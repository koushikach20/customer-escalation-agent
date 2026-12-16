import type { AuditEvent, ResolveResponse, Resolution } from '../api/contracts'
import { Badge, SectionCard } from '../components/ui'
import { emailTool, eventSummary, eventTitle, execution, internalTickets, record, refundTool, string } from './audit'
import { label, money, Timestamp } from './workspace'

const hardRules = new Set([
  'legal_threat', 'fraud_suspected', 'repeat_refunder', 'low_confidence', 'injection_suspected', 'amount_above_limit',
])

export function Evidence({ resolution, trace }: { resolution: Resolution; trace: AuditEvent[] }) {
  return <div className="workflow-grid">
    <SectionCard title="Policy citations">
      <p className="muted">Dense semantic search uses the embedding model alongside BM25 keyword search. Reciprocal rank fusion combines their rankings. The workflow checks policy versions for applicability before grounding the cited clauses.</p>
      {trace.filter(item => item.type === 'policy_retrieved').map(item => <p key={item.event_id}>{eventSummary(item, trace)}</p>)}
      <p>Retrieval hits are candidates. Final citations appear below.</p>
      {resolution.policy_citations?.length ? <ul className="evidence-list">{resolution.policy_citations.map((citation, index) =>
        <li key={`${citation.chunk_id}-${index}`}>
          <strong>{citation.doc_id}</strong><p>Section {citation.section} · Version {citation.version ?? 'unavailable'}</p>
          <p className="technical">Chunk {citation.chunk_id}</p>
        </li>,
      )}</ul> : <p className="muted">No policy citations returned.</p>}
    </SectionCard>
    <SectionCard title="Enterprise tool evidence">
      {resolution.tool_evidence?.length ? <ul className="evidence-list">{resolution.tool_evidence.map((reference, index) => {
        const events = trace.filter(event => event.actor === `tool:${reference.tool}` && event.payload.call_id === reference.call_id)
        return <li key={`${reference.call_id}-${index}`}>
          <strong>{label(reference.tool)}</strong>
          <p className="technical">Tool evidence reference {reference.call_id}</p>
          {events.map(event => <p key={event.event_id}>{eventTitle(event)}
            {typeof event.payload.attempts === 'number' ? ` · Attempts ${event.payload.attempts}` : ''}
            {string(event.payload.code) ? ` · ${label(String(event.payload.code))}` : ''}</p>)}
        </li>
      })}</ul> : <p className="muted">No tool evidence references returned.</p>}
    </SectionCard>
  </div>
}

export function Verification({ request, trace }: { request: ResolveResponse; trace: AuditEvent[] }) {
  const verifier = request.verifier
  const { resolution } = request
  const event = [...trace].reverse().find(item => item.type === 'verifier_result' && item.payload.passed === verifier?.passed
    && item.payload.score === verifier?.groundedness_score)
  const provider = string(event?.payload.provider)
  const bypass = trace.some(item => item.type === 'escalated' && item.payload.node === 'hard_rule_check')
    || (resolution?.escalation_reasons ?? []).some(reason => hardRules.has(reason))
  const notApplicable = resolution?.decision === 'needs_info' || (bypass && !trace.some(item => item.type === 'verifier_result'))
  return <SectionCard title="Grounding verification">
    {verifier ? <>
      <div className="workflow-actions"><Badge tone={verifier.passed ? 'success' : 'danger'}>{verifier.passed ? 'Passed' : 'Failed'}</Badge>
        <strong>Grounding score {verifier.groundedness_score.toFixed(2)}</strong></div>
      <p>Recorded <Timestamp value={verifier.checked_at} /></p>
      {provider && <p>Verifier provider {provider}</p>}
      <p className="muted">Grounding threshold 0.90{event?.payload.node === 'approval_edit' && ' · Edited proposal reverified'}</p>
      <h3>Unsupported claims</h3>
      {verifier.unsupported_claims?.length ? <ul className="plain-list">
        {verifier.unsupported_claims.map((claim, index) => <li key={index}>{claim}</li>)}
      </ul> : <p className="muted">None returned.</p>}
    </> : <p>{notApplicable ? 'Not applicable to this workflow path.' : 'Verifier result unavailable.'}</p>}
  </SectionCard>
}

export function ProposedActions({ resolution, open }: { resolution: Resolution; open: boolean }) {
  return <SectionCard title="Proposed actions and customer preview">
    <p className="muted">Draft wording and proposed amounts are previews. Check execution evidence for confirmed outcomes.</p>
    {resolution.proposed_actions?.length ? <ul className="evidence-list">{resolution.proposed_actions.map((action, index) =>
      <li key={`${action.tool}-${index}`}>
        {action.tool === emailTool ? <>
          <h3>{open ? 'Future conditional email' : 'Proposed customer email'} </h3>
          <p className="muted">The dependent email requires confirmed refund success.</p>
          {string(action.args.customer_id) && <p>Customer {String(action.args.customer_id)}</p>}
          <strong>{string(action.args.subject) ?? 'Subject unavailable'}</strong>
          <p className="message-copy">{string(action.args.body) ?? 'Body unavailable'}</p>
        </> : <>
          <h3>{action.tool === refundTool ? 'Proposed refund' : label(action.tool)}</h3>
          {action.tool === refundTool && <p>{money(action.args.amount, resolution.currency)} · Order {string(action.args.order_id) ?? 'unavailable'}</p>}
        </>}
        <details><summary>Action arguments</summary><pre>{JSON.stringify(action.args, null, 2)}</pre></details>
      </li>)}</ul> : <p className="muted">No proposed actions returned.</p>}
    {resolution.customer_message_draft != null && <div className="draft">
      <h3>Generated customer-message preview</h3>
      <p className="message-copy">{resolution.customer_message_draft}</p>
    </div>}
  </SectionCard>
}

export function ExecutionPanel({ request, trace, available }: {
  request: ResolveResponse; trace: AuditEvent[]; available: boolean
}) {
  const refund = execution(request, trace, refundTool, available)
  const emailResult = execution(request, trace, emailTool, available)
  const refundBlockedEmail = ['failed', 'unknown outcome'].includes(refund.state)
    && emailResult.state === 'unconfirmed' && !emailResult.event
    && !trace.some(event => event.request_id === request.request_id && event.actor === `tool:${emailTool}`)
  const email = refundBlockedEmail ? { ...emailResult, state: 'not executed' } : emailResult
  const tickets = internalTickets(request.request_id, trace)
  const refundAmount = refund.receipt?.amount
  const currency = request.resolution?.amount === refundAmount ? request.resolution?.currency : undefined
  const accepted = request.approval?.status === 'approved' || request.approval?.status === 'edited'
  return <SectionCard title="Execution evidence" id="execution-evidence">
    {!available && <p className="muted">Audit evidence unavailable. Execution could not be confirmed.</p>}
    {available && accepted && refund.state === 'unconfirmed' &&
      <p className="notice">The decision was accepted. The refund is still unconfirmed.</p>}
    {refund.state === 'succeeded' && ['failed', 'unknown outcome'].includes(email.state)
      && <p className="notice">The refund succeeded. The dependent email requires follow-up.</p>}
    <ul className="evidence-list">
      <li><h3>Refund</h3><Badge tone={refund.state === 'succeeded' ? 'success' : refund.state === 'failed' ? 'danger' : 'neutral'}>{refund.state}</Badge>
        {refund.event?.payload.outcome === 'prepared' && <p>Refund prepared · confirmation pending.</p>}
        {refund.receipt && <p>{money(refundAmount, currency)} · Refund {string(refund.receipt.refund_id)} · Order {string(refund.receipt.order_id)} · <Timestamp value={string(refund.receipt.issued_at) ?? refund.event?.ts} /></p>}
        {refund.event && string(refund.event.payload.code) && <p>{label(String(refund.event.payload.code))}</p>}
      </li>
      <li><h3>Customer email</h3><Badge tone={email.state === 'sent' || email.state === 'queued' ? 'success' : email.state === 'failed' ? 'danger' : 'neutral'}>{email.state}</Badge>
        {request.approval?.status === 'pending' && email.state === 'not executed' && request.resolution?.proposed_actions?.some(action => action.tool === emailTool) &&
          <p>Waiting for authorization and confirmed refund success.</p>}
        {email.receipt && <p>Message {string(email.receipt.message_id)} · Audit time <Timestamp value={email.event?.ts} /></p>}
        {email.state === 'queued' && <p>Queued by the synthetic backend. Delivery is unconfirmed.</p>}
        {refundBlockedEmail && <p>The refund outcome blocked the dependent email.</p>}
        {email.event && string(email.event.payload.code) && <p>{label(String(email.event.payload.code))}</p>}
      </li>
      <li><h3>Internal escalation ticket</h3>
        {tickets.length ? tickets.map(({ id, event }) => <p key={event.event_id}><Badge tone="warning">Open</Badge> {id} · <Timestamp value={event.ts} /></p>)
          : <p className="muted">No confirmed ticket receipt.</p>}
      </li>
    </ul>
    {[refund.state, email.state].includes('unknown outcome') &&
      <p className="notice">Keep the request ID and reconcile the action with the audit and enterprise records before attempting any replacement action.</p>}
  </SectionCard>
}

export function AuditTimeline({ trace, all = trace, request }: { trace: AuditEvent[]; all?: AuditEvent[]; request?: ResolveResponse }) {
  return <SectionCard title="Audit timeline" id="audit-timeline">
    {trace.length ? <ol className="timeline">{trace.map(event =>
      <li key={event.event_id}>
        <details>
          <summary><span>#{all.indexOf(event) + 1} </span><strong>{eventTitle(event)}</strong> <span>{event.actor} · <Timestamp value={event.ts} />
            {string(event.payload.provider) && <> · Provider {string(event.payload.provider)}</>}</span>
            <span className="event-info">{eventSummary(event, all, request)}</span>
          </summary>
          <p className="technical">Event {event.event_id} · {event.type}</p>
          <pre tabIndex={0} aria-label="Event payload">{JSON.stringify(record(event.payload) ?? {}, null, 2)}</pre>
        </details>
      </li>,
    )}</ol> : <p className="muted">No audit events returned.</p>}
  </SectionCard>
}
