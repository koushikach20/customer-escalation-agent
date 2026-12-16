import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from '../App'
import type { AuditEvent, ResolveResponse } from '../api/contracts'
import { localRequests, rememberRequest } from '../workflow/workspace'
import { receiptCounts } from './data'

const at = '2026-12-12T09:00:00Z'
const key = 'resolver.workspace:/api'
const refundKey = 'paid:issue_refund:example'
const emailKey = 'paid:send_customer_email:example'

function result(id: string, status: ResolveResponse['status'] = 'completed'): ResolveResponse {
  return {
    request_id: id, status,
    approval: null,
    resolution: {
      request_id: id, intent: 'refund', decision: status === 'escalated' ? 'escalate' : 'eligible',
      amount: status === 'escalated' ? null : 1799, currency: 'INR', reasoning: 'Synthetic evidence.',
      confidence: 1, requires_approval: status === 'pending_approval', policy_citations: [], tool_evidence: [],
      escalation_reasons: [], missing_info: [], proposed_actions: [],
    },
  }
}

const paid = result('paid')
paid.resolution!.proposed_actions = [
  { tool: 'issue_refund', args: { idempotency_key: refundKey, amount: 1799, order_id: '3310' } },
  { tool: 'send_customer_email', args: { idempotency_key: emailKey } },
]
paid.approval = {
  approval_id: 'appr_paid', request_id: 'paid', created_at: at, required_role: 'support_agent',
  args: paid.resolution!.proposed_actions[0].args, tool: 'issue_refund', status: 'approved', risk_summary: 'Synthetic evidence.',
}
const pending = { ...result('review', 'pending_approval'), approval: { ...paid.approval, request_id: 'review', approval_id: 'appr_review', status: 'pending' as const } }

function event(event_id: string, type: AuditEvent['type'], actor: string, payload: AuditEvent['payload'], request_id = 'paid'): AuditEvent {
  return { event_id, type, actor, payload, request_id, ts: at }
}
const refund = event('refund', 'action_executed', 'tool:issue_refund', {
  idempotency_key: refundKey, outcome: 'confirmed',
  receipt: { refund_id: 'rf_1', order_id: '3310', amount: 1799, idempotency_key: refundKey, status: 'succeeded', issued_at: at },
})
const queued = event('email', 'action_executed', 'tool:send_customer_email', {
  idempotency_key: emailKey, outcome: 'confirmed', receipt: { message_id: 'mail_1', status: 'queued' },
})
const ticket = event('ticket', 'action_executed', 'tool:create_escalation_ticket', {
  idempotency_key: 'escalated:create_escalation_ticket:example', receipt: { ticket_id: 'ticket_1', status: 'open' },
}, 'escalated')

const reply = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status })

function browser(path: string, handler: (path: string) => Response | Promise<Response>) {
  const fetch = vi.fn((url: string, options?: RequestInit) => {
    if (options?.method !== 'GET') throw new Error('Workspace navigation must use GET')
    return Promise.resolve(url === '/api/health' ? reply({ status: 'ok' }) : handler(url))
  })
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><App /></MemoryRouter>
  </QueryClientProvider>)
  return fetch
}

function seed(...ids: string[]) {
  localStorage.setItem(key, JSON.stringify(ids.map(id => ({ id, at }))))
}

function metric(title: string) {
  return screen.getByText(title).closest('.metric')?.querySelector('strong')?.textContent
}

beforeEach(() => { localStorage.clear() })
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('counts workspace request outcomes and actual pending approvals under separate scopes', async () => {
  seed('paid', 'review', 'escalated')
  const fetch = browser('/', url => {
    if (url.includes('/approvals?status=pending')) return reply([pending.approval, { ...pending.approval, approval_id: 'appr_other', request_id: 'other' }])
    if (url.endsWith('/paid/trace')) return reply([refund, refund, queued])
    if (url.endsWith('/escalated/trace')) return reply([ticket])
    if (url.endsWith('/trace')) return reply([])
    if (url.endsWith('/review')) return reply(pending)
    if (url.endsWith('/escalated')) return reply(result('escalated', 'escalated'))
    return reply(paid)
  })
  await waitFor(() => expect(metric('Confirmed escalation tickets')).toBe('1'))
  await screen.findByText('2 pending approvals')
  expect(metric('Known workspace requests')).toBe('3')
  expect(metric('Completed requests')).toBe('1')
  expect(metric('Escalated requests')).toBe('1')
  expect(metric('Successful refunds')).toBe('1')
  expect(metric('Mock emails queued')).toBe('1')
  expect(metric('Mock emails sent')).toBe('0')
  screen.getByRole('meter', { name: 'Eligible' })
  expect(fetch.mock.calls.every(([, options]) => options?.method === 'GET')).toBe(true)
})

it('deduplicates replayed receipts and excludes merely approved or mismatched actions', () => {
  const wrong = { ...refund, payload: { ...refund.payload, idempotency_key: 'different' } }
  expect(receiptCounts([{ request: paid, trace: [wrong] }, { request: pending, trace: [] }])).toEqual({
    refunds: 0, queued: 0, sent: 0, failed: 0, tickets: 0,
  })
  const source = { request: paid, trace: [refund, queued] }
  const sent = event('sent', 'action_executed', 'tool:send_customer_email', {
    idempotency_key: emailKey, outcome: 'confirmed', receipt: { message_id: 'mail_1', status: 'sent' },
  })
  expect(receiptCounts([source, source, { request: paid, trace: [sent] }])).toEqual({
    refunds: 1, queued: 0, sent: 1, failed: 0, tickets: 0,
  })
})

it('marks missing request lookups and traces as incomplete rather than confirmed zeros', async () => {
  seed('paid', 'missing')
  browser('/', url => {
    if (url.includes('/approvals')) return reply({ detail: 'Queue unavailable' }, 503)
    if (url.endsWith('/paid')) return reply(paid)
    return reply({ detail: 'Lookup unavailable' }, 503)
  })
  await screen.findByText('Queue unavailable')
  await waitFor(() => expect(metric('Successful refunds')).toBe('Unavailable'))
  expect(metric('Completed requests')).toBe('≥ 1')
  expect(metric('Escalated requests')).toBe('Unavailable')
  screen.getByText('Audit coverage 0 of 2 indexed requests. Mock queueing and sending are separate outcomes.')
})

it('bounds concurrent history reads', async () => {
  const ids = Array.from({ length: 8 }, (_, index) => `request_${index}`)
  seed(...ids)
  let active = 0
  let peak = 0
  const fetch = browser('/requests', async url => {
    active += 1
    peak = Math.max(peak, active)
    await new Promise(resolve => setTimeout(resolve, 30))
    active -= 1
    return reply(result(url.split('/').at(-1)!))
  })
  await waitFor(() => expect(screen.getAllByText('completed')).toHaveLength(9))
  expect(peak).toBe(4)
  expect(fetch.mock.calls.filter(([url]) => url.includes('/requests/'))).toHaveLength(8)
  expect(fetch.mock.calls.some(([url]) => url.endsWith('/trace'))).toBe(false)
})

it('repairs malformed local entries, deduplicates IDs and stores only navigation metadata', () => {
  localStorage.setItem(key, 'invalid')
  expect(localRequests()).toEqual([])
  localStorage.setItem(key, JSON.stringify([null, { id: 'bad id', at }, { id: 'paid', at, customer: 'extra' }, { id: 'paid', at }]))
  rememberRequest('review')
  rememberRequest('paid')
  expect(localRequests().map(item => item.id)).toEqual(['review', 'paid'])
  const stored = JSON.parse(localStorage.getItem(key)!)
  expect(Object.keys(stored[1]).sort()).toEqual(['at', 'id'])
})

it('filters history locally and opens a manually looked-up request', async () => {
  seed('paid', 'missing')
  const fetch = browser('/requests', url => url.endsWith('/missing')
    ? reply({ detail: 'Unknown request' }, 404) : url.endsWith('/trace') ? reply([]) : reply(result(url.split('/').at(-1)!)))
  await screen.findByText('Unknown request')
  const search = screen.getByRole('textbox', { name: /Search request ID/ })
  fireEvent.change(search, { target: { value: 'eligible' } })
  expect(screen.queryByRole('link', { name: 'missing' })).toBeNull()
  fireEvent.change(screen.getByRole('combobox', { name: 'Workflow status' }), { target: { value: 'escalated' } })
  screen.getByText('No matching requests')
  fireEvent.change(screen.getByRole('textbox', { name: 'Request ID' }), { target: { value: 'external_42' } })
  fireEvent.click(screen.getByRole('button', { name: 'Open request' }))
  await screen.findByText('Request ID: external_42')
  await waitFor(() => expect(localRequests().some(item => item.id === 'external_42')).toBe(true))
  expect(fetch.mock.calls.every(([, options]) => options?.method === 'GET')).toBe(true)
})

it('loads and filters an ordered trace, including provider and unknown event types', async () => {
  seed('paid')
  const prepared = event('prepare', 'tool_called', 'tool:issue_refund', { outcome: 'prepared' })
  const parsed = event('parse', 'intent_parsed', 'agent', { provider: 'fake' })
  const unknown = event('future', 'future_event' as AuditEvent['type'], 'agent', {})
  const fetch = browser('/audit', () => reply([prepared, parsed, refund, unknown]))
  fireEvent.change(screen.getByRole('combobox', { name: 'Known workspace request' }), { target: { value: 'paid' } })
  await screen.findByText('Action prepared')
  expect(screen.getAllByRole('listitem').map(row => row.querySelector('strong')?.textContent)).toEqual([
    'Action prepared', 'Intent parsed', 'Action receipt recorded', 'future_event',
  ])
  screen.getByText(/Provider fake/)
  fireEvent.change(screen.getByRole('combobox', { name: 'Event type' }), { target: { value: 'action_executed' } })
  expect(screen.queryByText('Action prepared')).toBeNull()
  expect(screen.getAllByRole('listitem')).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: 'Refresh trace' }))
  await waitFor(() => expect(fetch.mock.calls.filter(([url]) => url.endsWith('/paid/trace'))).toHaveLength(2))
})

it('opens a backend request ID that shares the request form route name', async () => {
  browser('/requests', url => url.endsWith('/trace') ? reply([]) : reply(result('new')))
  fireEvent.change(screen.getByRole('textbox', { name: 'Request ID' }), { target: { value: 'new' } })
  fireEvent.click(screen.getByRole('button', { name: 'Open request' }))
  await screen.findByText('Request ID: new')
  await screen.findByText('Eligible')
})

it.each([200, 503])('shows an audit empty or error state for HTTP %s', async status => {
  browser('/audit?request=paid', () => status === 200 ? reply([]) : reply({ detail: 'Audit unavailable' }, status))
  await screen.findByText(status === 200 ? 'No audit events returned.' : 'Audit unavailable')
})

it('shows golden expectations separately and prefills the exact policy-version input without mutation', async () => {
  const fetch = browser('/scenarios', () => reply([]))
  expect(screen.getAllByRole('heading', { name: 'Golden expectation' })).toHaveLength(7)
  const damage = screen.getByRole('heading', { name: 'S1 Damaged goods' }).closest('section')!
  screen.getByText(/historical golden case expected a ₹1,299/)
  screen.getByText(/cannot establish scheduled pickup/)
  within(damage).getByText(/Live behavior varies/)
  fireEvent.click(screen.getByRole('link', { name: 'Use S11 input' }))
  await screen.findByRole('heading', { name: 'New request' })
  expect(screen.getByLabelText<HTMLInputElement>('Customer ID (optional)').value).toBe('C021')
  expect(screen.getByLabelText<HTMLTextAreaElement>('Customer complaint').value).toBe(
    'Customer wants to return order #4400, delivered about four weeks ago. He changed his mind.',
  )
  expect(fetch.mock.calls.some(([, options]) => options?.method === 'POST')).toBe(false)
  expect(localRequests()).toEqual([])
})
