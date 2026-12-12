import { useWorkspaceRequests } from '../api/queries'
import type { AuditEvent, ResolveResponse, Resolution } from '../api/contracts'
import { emailTool, execution, internalTickets, refundTool, string } from '../workflow/audit'
import { localRequests } from '../workflow/workspace'

export const decisions: Record<Resolution['decision'], string> = {
  eligible: 'Eligible', not_eligible: 'Ineligible', needs_info: 'Needs information', escalate: 'Escalate',
}

export function useRequestRows() {
  const records = localRequests()
  const queries = useWorkspaceRequests(records.map(record => record.id))
  return records.map((record, index) => ({ ...record, query: queries[index] }))
}

export type RequestRow = ReturnType<typeof useRequestRows>[number]

/** Count distinct receipts already matched by the request workspace's execution rules. */
export function receiptCounts(sources: { request: ResolveResponse; trace: AuditEvent[] }[]) {
  const refunds = new Set<string>()
  const email = new Map<string, 'queued' | 'sent' | 'failed'>()
  const tickets = new Set<string>()
  for (const { request, trace } of sources) {
    const refund = execution(request, trace, refundTool, true)
    const refundId = string(refund.receipt?.refund_id)
    if (refund.state === 'succeeded' && refundId) refunds.add(refundId)
    const message = execution(request, trace, emailTool, true)
    const messageId = string(message.receipt?.message_id)
    if (messageId && (message.state === 'queued' || message.state === 'sent' || message.state === 'failed')) {
      const previous = email.get(messageId)
      if (!previous || (previous === 'queued' && message.state !== 'queued')) email.set(messageId, message.state)
    }
    for (const ticket of internalTickets(request.request_id, trace)) tickets.add(ticket.id)
  }
  const outcomes = [...email.values()]
  return {
    refunds: refunds.size,
    queued: outcomes.filter(state => state === 'queued').length,
    sent: outcomes.filter(state => state === 'sent').length,
    failed: outcomes.filter(state => state === 'failed').length,
    tickets: tickets.size,
  }
}
