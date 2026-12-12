import type { AuditEvent, Fields, ResolveResponse } from '../api/contracts'

export function record(value: unknown): Fields | undefined {
  return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Fields : undefined
}

export function string(value: unknown): string | undefined {
  return typeof value === 'string' && value.length ? value : undefined
}

export const refundTool = 'issue_refund'
export const emailTool = 'send_customer_email'
export const ticketTool = 'create_escalation_ticket'
export type WriteTool = typeof refundTool | typeof emailTool
export type Execution = {
  state: 'unconfirmed' | 'not executed' | 'unknown outcome' | 'failed' | 'succeeded' | 'queued' | 'sent'
  receipt?: Fields
  event?: AuditEvent
}

/** Find receipts only within the request and for its planned or durably prepared action. */
export function execution(request: ResolveResponse, trace: AuditEvent[], tool: WriteTool, traceAvailable: boolean): Execution {
  if (!traceAvailable) return { state: 'unconfirmed' }
  const events = trace.filter(event => event.request_id === request.request_id && event.actor === `tool:${tool}`)
  const args = request.resolution?.proposed_actions?.find(action => action.tool === tool)?.args
    ?? (request.approval?.tool === tool ? request.approval.args : undefined)
  const prepared = events.filter(event => event.type === 'tool_called' && event.payload.outcome === 'prepared')
  const plannedKey = string(args?.idempotency_key)
  const key = plannedKey ?? [...prepared].reverse().map(event => string(event.payload.idempotency_key))
    .find(candidate => candidate?.startsWith(`${request.request_id}:${tool}:`))
  const matching = events.filter(event => key && event.payload.idempotency_key === key)
  for (const event of matching) {
    const receipt = record(event.payload.receipt)
    if (event.type !== 'action_executed' || event.payload.outcome !== 'confirmed' || !receipt) continue
    if (tool === refundTool && string(receipt.refund_id) && string(receipt.order_id)
        && typeof receipt.amount === 'number' && Number.isFinite(receipt.amount) && receipt.amount > 0
        && receipt.idempotency_key === key && (!args || (args.order_id === receipt.order_id && args.amount === receipt.amount))
        && (receipt.status === 'succeeded' || receipt.status === 'failed')) {
      return { state: receipt.status, event, receipt }
    }
    if (tool === emailTool && string(receipt.message_id)
        && (receipt.status === 'queued' || receipt.status === 'sent' || receipt.status === 'failed')) {
      return { state: receipt.status, event, receipt }
    }
  }
  const failure = [...matching].reverse().find(event => event.type === 'tool_failed'
    && (event.payload.outcome === 'unknown' || event.payload.outcome === 'rejected'))
  if (failure) return { state: failure.payload.outcome === 'unknown' ? 'unknown outcome' : 'failed', event: failure }
  const accepted = request.approval?.status === 'approved' || request.approval?.status === 'edited'
  return { state: accepted || matching.some(item => item.payload.outcome === 'prepared') ? 'unconfirmed' : 'not executed' }
}

export function internalTickets(requestId: string, trace: AuditEvent[]) {
  return trace.flatMap(event => {
    const receipt = record(event.payload.receipt)
    const id = string(receipt?.ticket_id)
    const key = string(event.payload.idempotency_key)
    return event.request_id === requestId && event.type === 'action_executed'
      && event.actor === `tool:${ticketTool}` && receipt?.status === 'open'
      && id && key?.startsWith(`${requestId}:${ticketTool}:`)
      ? [{ id, event }] : []
  })
}

const eventLabels: Record<string, string> = {
  request_received: 'Request received',
  intent_parsed: 'Intent parsed',
  policy_retrieved: 'Policy retrieval',
  tool_called: 'Tool called',
  tool_failed: 'Tool failure',
  verifier_result: 'Verification result',
  approval_requested: 'Approval requested',
  approval_decided: 'Approval decision',
  action_executed: 'Action receipt recorded',
  escalated: 'Escalated',
  response_returned: 'Response returned',
}

export function eventTitle(event: AuditEvent) {
  const { outcome, node } = event.payload
  if (event.type === 'intent_parsed' && node === 'hard_rule_check') return 'Risk check'
  if (event.type === 'tool_called' && outcome === 'prepared') return 'Action prepared'
  if (event.type === 'tool_failed' && outcome === 'unknown') return 'Action outcome unknown'
  if (event.type === 'approval_decided' && outcome === 'submission_blocked') return 'Decision submission blocked'
  return Object.hasOwn(eventLabels, event.type) ? eventLabels[event.type] : event.type
}
