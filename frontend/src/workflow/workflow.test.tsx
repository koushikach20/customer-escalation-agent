import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from '../App'
import type { AuditEvent, ResolveResponse } from '../api/contracts'
import { AuditTimeline, ExecutionPanel, Verification } from './Evidence'

const id = 'req_demo'
const ts = '2026-12-12T06:10:22Z'
const refundKey = `${id}:issue_refund:abc`
const emailKey = `${id}:send_customer_email:def`
const refundAction = { tool: 'issue_refund', args: { idempotency_key: refundKey, order_id: '3310', amount: 1799 } } as const
const emailAction = { tool: 'send_customer_email', args: { idempotency_key: emailKey, subject: 'Refund review', body: 'The proposed amount is 1799.' } } as const
const request: ResolveResponse = {
  request_id: id, status: 'pending_approval',
  resolution: {
    request_id: id, amount: 1799, currency: 'INR', intent: 'refund', decision: 'eligible', confidence: 0.87,
    requires_approval: true, reasoning: 'Two payments matched.',
    policy_citations: [{ doc_id: 'duplicate-charge-policy', section: '1.2', version: '1', chunk_id: 'policy#1.2' }],
    tool_evidence: [{ tool: 'get_payments', call_id: 'tool_1' }], missing_info: [], escalation_reasons: [],
    proposed_actions: [refundAction, emailAction], customer_message_draft: 'Your refund has been sent.',
  },
  approval: {
    approval_id: 'appr_req_demo', request_id: id, args: refundAction.args, tool: refundAction.tool,
    status: 'pending', required_role: 'support_agent', risk_summary: 'Two matching payments',
    created_at: ts, expires_at: '2099-01-01T00:00:00Z',
  },
  verifier: { passed: true, groundedness_score: 1, checked_at: ts, unsupported_claims: [] },
}

function event(event_id: string, type: AuditEvent['type'], actor: string, payload: AuditEvent['payload']): AuditEvent {
  return { event_id, type, actor, payload, request_id: id, ts }
}
const approved: ResolveResponse = { ...request, status: 'completed', approval: { ...request.approval!, status: 'approved' } }
const refundReceipt = event('first', 'action_executed', 'tool:issue_refund', {
  idempotency_key: refundKey, outcome: 'confirmed',
  receipt: { idempotency_key: refundKey, refund_id: 'ref_1', order_id: '3310', amount: 1799, status: 'succeeded', issued_at: ts },
})
const queued = event('second', 'action_executed', 'tool:send_customer_email', {
  idempotency_key: emailKey, outcome: 'confirmed', receipt: { message_id: 'message_1', status: 'queued' },
})
const ticket = event('ticket', 'action_executed', 'tool:create_escalation_ticket', {
  idempotency_key: `${id}:create_escalation_ticket:abc`, receipt: { ticket_id: 'ticket_1', status: 'open' },
})

const reply = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
type Handler = (path: string, init?: RequestInit) => Response | Promise<Response>

function browser(path: string, handler: Handler) {
  const fetch = vi.fn((url: string, init?: RequestInit) => {
    const endpoint = new URL(url, 'http://localhost').pathname
    return Promise.resolve(endpoint === '/api/health' ? reply({ status: 'ok' }) : handler(url, init))
  })
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}><App /></MemoryRouter>
  </QueryClientProvider>)
  return fetch
}

beforeEach(() => {
  localStorage.clear()
  HTMLDialogElement.prototype.showModal = function () { this.open = true }
  HTMLDialogElement.prototype.close = function () { this.open = false }
})
afterEach(() => { cleanup(); vi.unstubAllGlobals() })

it('prefills the actual scenario and starts one POST even on repeated submission', async () => {
  let complete!: (response: Response) => void
  let body: { request_id: string; text: string; customer_id: string }
  const fetch = browser('/requests/new?scenario=S4', (url, init) => {
    if (url.endsWith('/resolve')) {
      body = JSON.parse(String(init?.body))
      return new Promise<Response>(resolve => { complete = resolve })
    }
    if (url.endsWith('/trace')) return reply([])
    return reply({ ...request, request_id: body.request_id })
  })
  const submit = screen.getByRole<HTMLButtonElement>('button', { name: 'Submit request' })
  expect(fetch.mock.calls.some(([url]) => url.endsWith('/resolve'))).toBe(false)
  fireEvent.submit(submit.form!)
  fireEvent.submit(submit.form!)
  const calls = fetch.mock.calls.filter(([url]) => url.endsWith('/resolve'))
  expect(calls).toHaveLength(1)
  const payload = JSON.parse(String(calls[0][1]?.body))
  expect(payload).toMatchObject({ request_id: expect.stringMatching(/^[\da-f-]{36}$/), customer_id: 'C004', text: 'Customer was charged twice for order #3310.' })
  await act(async () => { complete(reply({ ...request, request_id: payload.request_id })) })
  await screen.findByRole('heading', { name: 'Request detail' })
  await screen.findByText('Original submission · current browser session')
})

it('looks up an ambiguous submission and explicitly retries only the original payload after 404', async () => {
  const fetch = browser('/requests/new?scenario=S5', url => {
    if (url.endsWith('/resolve')) return reply({ detail: 'Workflow busy' }, 503)
    return reply({ detail: 'Unknown request' }, 404)
  })
  fireEvent.click(screen.getByRole('button', { name: 'Submit request' }))
  await screen.findByText('Workflow busy')
  const original = fetch.mock.calls.find(([, init]) => init?.method === 'POST')![1]?.body
  fireEvent.click(screen.getByRole('button', { name: 'Check saved request' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Resubmit same request' }))
  await waitFor(() => expect(fetch.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(2))
  expect(fetch.mock.calls.filter(([, init]) => init?.method === 'POST').map(([, init]) => init?.body)).toEqual([original, original])
  const recoveredId = JSON.parse(String(original)).request_id
  expect(fetch.mock.calls.some(([url, init]) => url.endsWith(`/requests/${recoveredId}`) && init?.method === 'GET')).toBe(true)
})

it('validates a blank complaint without posting', () => {
  const fetch = browser('/requests/new', () => reply(null))
  fireEvent.change(screen.getByLabelText('Customer complaint'), { target: { value: '  ' } })
  fireEvent.click(screen.getByRole('button', { name: 'Submit request' }))
  screen.getByText('Enter a complaint containing 1 to 2,000 characters.')
  expect(fetch.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false)
})

it('loads a direct request URL, citations, previews and distinct grounding values', async () => {
  const verifier = event('verify', 'verifier_result', 'agent', { passed: true, score: 1, provider: 'offline-test' })
  browser(`/requests/${id}`, url => reply(url.endsWith('/trace') ? [verifier] : request))
  await screen.findByText('Eligible')
  screen.getByText('duplicate-charge-policy')
  screen.getByText('Section 1.2 · Version 1')
  screen.getByText('Tool evidence reference tool_1')
  await screen.findByText('Verifier provider offline-test')
  screen.getByText('Grounding score 1.00')
  screen.getByText('87%')
  screen.getByText('Generated customer-message preview')
  screen.getByText('Your refund has been sent.')
  expect(screen.queryByText('succeeded')).toBeNull()
})

it.each([
  ['needs_info', 'Needs information', [], 'order id', 'Not applicable to this workflow path.'],
  ['escalate', 'Escalate', ['legal_threat'], 'legal threat', 'Not applicable to this workflow path.'],
  ['escalate', 'Escalate', ['ungrounded_output'], 'ungrounded output', 'Verifier result unavailable.'],
] as const)('renders %s and nullable verifier fields', async (decision, title, reasons, detail, verdict) => {
  const result = { ...request, status: decision === 'escalate' ? 'escalated' : 'completed', verifier: null, approval: null,
    resolution: { ...request.resolution, decision, amount: null, escalation_reasons: reasons, missing_info: decision === 'needs_info' ? ['order_id'] : [],
      proposed_actions: [], customer_message_draft: null } }
  browser(`/requests/${id}`, url => reply(url.endsWith('/trace') ? (reasons.length && detail === 'legal threat' ? [ticket] : []) : result))
  await screen.findByText(title)
  screen.getByText(detail)
  screen.getByText(verdict)
  if (detail === 'legal threat') expect((await screen.findByText('Open')).parentElement?.textContent).toContain('ticket_1')
})

it('shows an explicit failed verifier and keeps the original recorded timestamp', () => {
  render(<Verification request={{ ...request, verifier: { passed: false, groundedness_score: 0.45,
    unsupported_claims: ['Unsupported claim'], checked_at: ts } }} trace={[]} />)
  screen.getByText('Failed')
  screen.getByText('Grounding score 0.45')
  screen.getByText('Unsupported claim')
  screen.getByText(/2026-12-12 06:10:22 UTC/)
})

it.each([
  ['approve', { decision: 'approve' }],
  ['reject', { decision: 'reject' }],
  ['edit', { decision: 'edit', edited_args: { amount: 1700, customer_message: 'Exact replacement body' } }],
] as const)('confirms %s once with the reviewer role and supported fields', async (mode, expected) => {
  let finish!: (response: Response) => void
  let current = request
  const fetch = browser(`/requests/${id}`, (url, init) => {
    if (init?.method === 'POST') return new Promise<Response>(resolve => { finish = resolve })
    return reply(url.endsWith('/trace') ? [] : current)
  })
  await screen.findByRole('button', { name: 'Review decision' })
  fireEvent.change(screen.getByLabelText('Demo reviewer role'), { target: { value: 'manager' } })
  fireEvent.change(screen.getByLabelText('Reviewer identifier'), { target: { value: 'demo_reviewer' } })
  fireEvent.change(screen.getByLabelText('Decision'), { target: { value: mode } })
  if (mode === 'edit') {
    fireEvent.change(screen.getByLabelText('Edited refund amount (optional)'), { target: { value: '1700' } })
    fireEvent.change(screen.getByLabelText('Replacement executable email body (optional)'), { target: { value: 'Exact replacement body' } })
  }
  fireEvent.click(screen.getByRole('button', { name: 'Review decision' }))
  expect(fetch.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(0)
  const confirm = within(await screen.findByRole('dialog')).getByRole('button', { name: 'Confirm' })
  fireEvent.click(confirm)
  fireEvent.click(confirm)
  const submissions = fetch.mock.calls.filter(([, init]) => init?.method === 'POST')
  expect(submissions).toHaveLength(1)
  expect(submissions[0][0]).toBe('/api/approvals/appr_req_demo/decision')
  expect(new Headers(submissions[0][1]?.headers).get('X-Role')).toBe('manager')
  expect(JSON.parse(String(submissions[0][1]?.body))).toEqual({ approval_id: 'appr_req_demo', approver: 'demo_reviewer', ...expected })
  current = mode === 'reject' ? { ...approved, approval: { ...approved.approval!, status: 'rejected' } } : approved
  finish(reply(current))
  await screen.findByText(mode === 'reject' ? 'rejected' : 'approved')
})

it.each([[403, 'Approver role is insufficient'], [409, 'A different decision was recorded'], [410, 'Approval expired']] as const)(
  'shows HTTP %s without retrying the decision', async (status, detail) => {
    const fetch = browser(`/requests/${id}`, (url, init) =>
      init?.method === 'POST' ? reply({ detail }, status) : reply(url.endsWith('/trace') ? [] : request),
    )
    await screen.findByRole('button', { name: 'Review decision' })
    fireEvent.change(screen.getByLabelText('Reviewer identifier'), { target: { value: 'reviewer' } })
    fireEvent.click(screen.getByRole('button', { name: 'Review decision' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Confirm' }))
    await screen.findByText(new RegExp(detail))
    expect(fetch.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1)
    if (status !== 403) expect(screen.queryByRole('button', { name: 'Review decision' })).toBeNull()
  },
)

it('blocks locally expired approval and supports server queue filters', async () => {
  browser(`/requests/${id}`, url => reply(url.endsWith('/trace') ? [] : { ...request, approval: { ...request.approval, expires_at: ts } }))
  await screen.findByText(/recorded expiry time has passed/)
  expect(screen.queryByRole('button', { name: 'Review decision' })).toBeNull()
  cleanup()
  const fetch = browser('/approvals', url => reply(url.endsWith('pending') ? [request.approval] : []))
  await screen.findByRole('link', { name: 'Review appr_req_demo' })
  fireEvent.change(screen.getByLabelText('Approval status'), { target: { value: 'expired' } })
  await screen.findByText('No expired approvals')
  expect(fetch.mock.calls.some(([url]) => url.endsWith('/approvals?status=expired'))).toBe(true)
})

it('keeps an approved refund unconfirmed for wrong keys, requests or prepared events', () => {
  render(<ExecutionPanel request={approved} available trace={[
    { ...refundReceipt, request_id: 'other' },
    { ...refundReceipt, payload: { ...refundReceipt.payload, idempotency_key: 'wrong-key' } },
    event('prepared', 'tool_called', 'tool:issue_refund', { idempotency_key: refundKey, outcome: 'prepared' }),
  ]} />)
  expect(screen.queryByText('succeeded')).toBeNull()
  expect(screen.getAllByText('unconfirmed')).toHaveLength(2)
})

it('shows a matching refund and queued email independently', () => {
  render(<ExecutionPanel request={approved} trace={[refundReceipt, queued]} available />)
  screen.getByText('succeeded')
  screen.getByText(/Refund ref_1/)
  screen.getByText('queued')
  screen.getByText(/Delivery is unconfirmed/)
})

it('does not confirm an unknown refund or imply the dependent email was attempted', () => {
  const failure = event('failure', 'tool_failed', 'tool:issue_refund', {
    outcome: 'unknown', idempotency_key: refundKey, code: 'timeout',
  })
  render(<ExecutionPanel request={approved} available trace={[failure]} />)
  expect(screen.queryByText('succeeded')).toBeNull()
  screen.getByText('unknown outcome')
  screen.getByText('not executed')
  screen.getByText(/reconcile the action/)
})

it.each(['unknown', 'rejected'] as const)('preserves a prepared and confirmed refund when later email outcome is %s', outcome => {
  const refundPrepared = event('refund_prepared', 'tool_called', 'tool:issue_refund', { outcome: 'prepared', idempotency_key: refundKey })
  const emailPrepared = event('email_prepared', 'tool_called', 'tool:send_customer_email', { outcome: 'prepared', idempotency_key: emailKey })
  const failure = event('failure', 'tool_failed', 'tool:send_customer_email', { outcome, idempotency_key: emailKey, code: 'timeout' })
  render(<ExecutionPanel request={{ ...approved, status: 'escalated', resolution: null }} available
    trace={[refundPrepared, refundReceipt, emailPrepared, failure, ticket]} />)
  screen.getByText('succeeded')
  screen.getByText(outcome === 'unknown' ? 'unknown outcome' : 'failed')
  screen.getByText(/dependent email requires follow-up/)
  screen.getByText(/ticket_1/)
})

it('preserves audit order, unknown event labels and the prepared-execution distinction', () => {
  render(<AuditTimeline trace={[
    event('prepared', 'tool_called', 'tool:issue_refund', { outcome: 'prepared' }),
    refundReceipt,
    event('unknown', 'future_event' as AuditEvent['type'], 'agent', {}),
  ]} />)
  expect(screen.getAllByRole('listitem').map(item => item.querySelector('summary strong')?.textContent)).toEqual([
    'Action prepared', 'Action receipt recorded', 'future_event',
  ])
  expect(screen.getAllByText(/2026-12-12 06:10:22 UTC/)).toHaveLength(3)
})

it('keeps prepared refunds unconfirmed after acceptance', () => {
  const prepared = event('ready', 'tool_called', 'tool:issue_refund', { outcome: 'prepared', idempotency_key: refundKey })
  render(<ExecutionPanel request={approved} trace={[prepared]} available />)
  screen.getByText(/Refund prepared/)
  screen.getByText(/still unconfirmed/)
  expect(screen.queryByText('succeeded')).toBeNull()
})

it('summarizes retrieval, role, server refusal, edits and validated receipts in sequence', () => {
  render(<AuditTimeline request={approved} trace={[
    event('policy', 'policy_retrieved', 'agent', { hit_count: 5, planned_queries: 2 }),
    event('review', 'approval_requested', 'agent', { role: 'manager' }),
    event('denied', 'approval_decided', 'service', { outcome: 'submission_blocked', http_status: 403 }),
    event('edit', 'verifier_result', 'agent', { node: 'approval_edit', score: 1, passed: true }),
    refundReceipt, queued,
  ]} />)
  screen.getByText(/5 retrieved hits · 2 planned queries/)
  screen.getByText('Required role: manager')
  screen.getByText(/Server blocked submission · HTTP 403/)
  screen.getByText('Edit reverification')
  screen.getByText(/Mock refund succeeded · Amount 1799/)
  screen.getByText(/Email queued · delivery unconfirmed/)
  screen.getByText('#6')
})

it('prevents a support reviewer from submitting manager-only decisions', async () => {
  const fetch = browser('/requests/' + id, url => reply(url.endsWith('/trace') ? [] : {
    ...request, approval: { ...request.approval, required_role: 'manager' },
  }))
  await screen.findByText(/selected demo role does not meet/)
  expect((screen.getByRole('button', { name: 'Review decision' }) as HTMLButtonElement).disabled).toBe(true)
  expect(fetch.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false)
})
