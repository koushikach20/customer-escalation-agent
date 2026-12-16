import { useQueryClient } from '@tanstack/react-query'
import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link } from 'react-router-dom'
import { ApiError, api } from '../api/client'
import type { ApprovalDecision, ApprovalRequest, ApprovalStatus, DemoRole, ResolveResponse } from '../api/contracts'
import { useApprovals } from '../api/queries'
import { Badge, Button, ConfirmationDialog, DataTable, EmptyState, ErrorState, Field, LoadingState, PageHeader, SectionCard } from '../components/ui'
import { emailTool, refundTool, string } from './audit'
import { errorText, label, money, requestLink, Timestamp, uncertain, validId } from './workspace'

const filters: ApprovalStatus[] = ['pending', 'approved', 'rejected', 'edited', 'expired']

export function ApprovalsPage() {
  const [status, setStatus] = useState<ApprovalStatus>('pending')
  const queue = useApprovals(status)
  return <>
    <PageHeader title="Approvals" description="Review requests that reached the human approval gate."
      action={<Button disabled={queue.isFetching} onClick={() => void queue.refetch()}>Refresh approvals</Button>} />
    <SectionCard title="Approval queue">
      <div className="workflow-form">
        <label className="field fit">Approval status
          <select value={status} onChange={event => setStatus(event.target.value as ApprovalStatus)}>
            {filters.map(value => <option key={value} value={value}>{label(value)}</option>)}
          </select>
        </label>
        {queue.isPending ? <LoadingState message="Loading approvals…" /> : queue.isError
          ? <ErrorState message={errorText(queue.error)} />
          : queue.data.length ? <DataTable<ApprovalRequest> caption="Approval queue" rows={queue.data} rowKey={row => row.approval_id}
            columns={[
              { title: 'Approval ID', render: row => row.approval_id },
              { title: 'Request ID', render: row => row.request_id },
              { title: 'Amount', render: row => row.tool === refundTool ? money(row.args.amount) : 'Unavailable' },
              { title: 'Required role', render: row => label(row.required_role) },
              { title: 'Status', render: row => <Badge tone={row.status === 'pending' ? 'warning' : 'neutral'}>{row.status}</Badge> },
              { title: 'Expiry', render: row => <Timestamp value={row.expires_at} /> },
              { title: 'Review', render: row => <Link className="text-link" to={requestLink(row.request_id)}
                aria-label={`Review ${row.approval_id}`}>Review</Link> },
            ]} />
          : <EmptyState title={`No ${status} approvals`}>The API returned an empty queue for this status.</EmptyState>}
      </div>
    </SectionCard>
  </>
}

type DecisionData = { body: ApprovalDecision; role: DemoRole; proposal: string }

export function ApprovalReview({ request, blocked, onSettled }: {
  request: ResolveResponse; blocked: boolean; onSettled: (requireRefresh: boolean) => void
}) {
  const approval = request.approval
  const cache = useQueryClient()
  const [role, setRole] = useState<DemoRole>('support_agent')
  const [reviewer, setReviewer] = useState('')
  const [comment, setComment] = useState('')
  const [mode, setMode] = useState<ApprovalDecision['decision']>('approve')
  const [amount, setAmount] = useState('')
  const [message, setMessage] = useState('')
  const [pending, setPending] = useState<DecisionData>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [now, setNow] = useState(Date.now)
  const lock = useRef(false)
  const expiry = approval?.expires_at ? Date.parse(approval.expires_at) : NaN
  useEffect(() => {
    if (approval?.status !== 'pending' || !Number.isFinite(expiry) || expiry <= Date.now()) return
    const timer = window.setTimeout(() => setNow(Date.now()), Math.min(expiry - Date.now() + 1, 2_147_483_647))
    return () => window.clearTimeout(timer)
  }, [approval?.status, expiry, now])

  if (!approval) return <SectionCard title="Human approval"><p>No approval record returned.</p></SectionCard>
  const refund = request.resolution?.proposed_actions?.find(action => action.tool === refundTool)
  const email = request.resolution?.proposed_actions?.find(action => action.tool === emailTool)
  const expiryUnavailable = !Number.isFinite(expiry)
  const expired = expiry <= now
  const isPending = request.status === 'pending_approval' && approval.status === 'pending'
  const planReady = Boolean(request.verifier?.passed && (refund || email)
    && (!refund || (typeof refund.args.amount === 'number' && string(refund.args.order_id) && string(refund.args.idempotency_key)))
    && (!email || (string(email.args.subject) && string(email.args.body) && string(email.args.idempotency_key))))
  const proposal = JSON.stringify({ approval, actions: request.resolution?.proposed_actions, verifier: request.verifier })
  const available = isPending && !expired && !expiryUnavailable && approval.request_id === request.request_id && !blocked && planReady
  const allowed = approval.required_role === 'support_agent' || (approval.required_role === 'manager' && role === 'manager')

  function review(event: FormEvent) {
    event.preventDefault()
    if (!approval || !available || !allowed || lock.current || Date.now() >= expiry) return
    setError('')
    const approver = reviewer.trim()
    if (!validId.test(approver)) {
      setError('Use a reviewer identifier of up to 80 letters, numbers, underscores or hyphens, starting with a letter or number.')
      return
    }
    const base = { approval_id: approval.approval_id, approver, ...(comment.trim() ? { comment: comment.trim() } : {}) }
    if (mode !== 'edit') {
      setPending({ body: { ...base, decision: mode }, role, proposal })
      return
    }
    const newAmount = amount.trim() ? Number(amount) : undefined
    const newMessage = message.trim() ? message : undefined
    if (newAmount !== undefined && (!refund || !/^\d+(\.\d{1,2})?$/.test(amount.trim())
        || !Number.isFinite(newAmount) || newAmount <= 0
        || (typeof refund.args.amount === 'number' && newAmount > refund.args.amount))) {
      setError('Enter a positive amount with up to two decimals and within the proposed refund amount.')
      return
    }
    if ((newMessage !== undefined && (!email || Array.from(newMessage).length > 4000))
        || (newAmount === undefined && newMessage === undefined)) {
      setError('Enter a supported amount or replacement email body to review the edit.')
      return
    }
    const edited_args = newAmount === undefined
      ? { customer_message: newMessage! }
      : { amount: newAmount, ...(newMessage !== undefined ? { customer_message: newMessage } : {}) }
    setPending({ body: { ...base, decision: 'edit', edited_args }, role, proposal })
  }

  async function submitDecision() {
    if (!pending || pending.proposal !== proposal || !available || Date.now() >= expiry || lock.current) return
    lock.current = true
    setBusy(true)
    setPending(undefined)
    try {
      const updated = await api.decide(pending.body, pending.role)
      await cache.cancelQueries({ queryKey: ['request', request.request_id] })
      cache.setQueryData(['request', request.request_id], updated)
      onSettled(false)
    } catch (failure) {
      const refresh = uncertain(failure) || (failure instanceof ApiError && [404, 409, 410].includes(failure.status ?? 0))
      setError(errorText(failure))
      if (refresh) onSettled(true)
      else void cache.invalidateQueries({ queryKey: ['trace', request.request_id] })
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  const edit = pending?.body.decision === 'edit' ? pending.body.edited_args : undefined
  return <SectionCard title="Human approval" id="human-approval">
    <div className="workflow-form">
      <dl className="facts">
        <div><dt>Approval ID</dt><dd>{approval.approval_id}</dd></div>
        <div><dt>Approval status</dt><dd><Badge tone={approval.status === 'pending' ? 'warning' : 'neutral'}>{approval.status}</Badge></dd></div>
        <div><dt>Required role</dt><dd>{label(approval.required_role)}</dd></div>
        <div><dt>Created</dt><dd><Timestamp value={approval.created_at} /></dd></div>
        <div><dt>Expiry</dt><dd><Timestamp value={approval.expires_at} /></dd></div>
        <div><dt>{approval.status === 'edited' ? 'Accepted proposal amount' : 'Original proposed refund'}</dt><dd>
          {money(approval.tool === refundTool ? approval.args.amount : refund?.args.amount, request.resolution?.currency)}
        </dd></div>
      </dl>
      {approval.risk_summary && <p><strong>Risk summary</strong> {approval.risk_summary}</p>}
      {isPending && expired && <p className="notice">The recorded expiry time has passed. Refresh the request to check the server status.</p>}
      {isPending && expiryUnavailable && <p className="notice">Approval expiry is unavailable.</p>}
      {isPending && !planReady && <p className="notice">The verified action plan is unavailable. Refresh before reviewing the proposal.</p>}
      {blocked && <p className="notice">Refresh the request and audit before taking another action.</p>}
      {error && <ErrorState message={error} />}
      {busy && <LoadingState message="Waiting for the decision and workflow result…" />}
      {available && <form className="workflow-form" onSubmit={review}>
        <p className="muted">Demo identity only. The selected role is sent as X-Role, and the API checks authority, expiry and edited content.</p>
        <fieldset disabled={busy} className="workflow-form">
          <label className="field fit">Demo reviewer role
            <select value={role} onChange={event => setRole(event.target.value as DemoRole)}>
              <option value="support_agent">Support agent</option><option value="manager">Manager</option>
            </select>
          </label>
          {!allowed && <p className="notice">The selected demo role does not meet the recorded requirement.</p>}
          <Field id="reviewer" label="Reviewer identifier" required maxLength={80} value={reviewer} onChange={event => setReviewer(event.target.value)} />
          <label className="field fit">Decision
            <select value={mode} onChange={event => setMode(event.target.value as ApprovalDecision['decision'])}>
              <option value="approve">Approve</option><option value="reject">Reject</option>
              {(refund || email) && <option value="edit">Edit and approve</option>}
            </select>
          </label>
          <p className="muted">{mode === 'edit' ? 'Edited content must pass reverification before execution.' :
            mode === 'reject' ? 'Rejection closes the proposal without authorizing its actions.' :
              'Approval authorizes the proposal. Check execution receipts for the outcome.'}</p>
          {mode === 'edit' && <>
            {refund && <Field id="edited-amount" label="Edited refund amount (optional)" inputMode="decimal"
              placeholder={String(refund.args.amount ?? '')} value={amount} onChange={event => setAmount(event.target.value)} />}
            {email && <label className="field">Replacement executable email body (optional)
              <textarea rows={4} value={message} onChange={event => setMessage(event.target.value)} />
            </label>}
          </>}
          <label className="field">Reviewer comment (optional)
            <textarea rows={2} maxLength={1000} value={comment} onChange={event => setComment(event.target.value)} />
          </label>
          <div><Button type="submit" className="primary" disabled={!allowed}>Review decision</Button></div>
        </fieldset>
      </form>}
      <ConfirmationDialog open={pending?.proposal === proposal && available} title={pending?.body.decision === 'reject' ? 'Confirm rejection' : 'Confirm approval'}
        onCancel={() => setPending(undefined)} onConfirm={() => void submitDecision()}>
        {pending && <>
          <p>{pending.body.decision === 'reject' ? 'Reject this proposal and close the approval.'
            : 'Authorize the reviewed proposal for backend verification and execution.'}</p>
          <p>Reviewer {pending.body.approver} · {label(pending.role)}</p>
          {pending.body.decision !== 'reject' && <>
            {refund && <p>Original refund {money(refund.args.amount, request.resolution?.currency)}
              {edit?.amount !== undefined && <> · Edited refund {money(edit.amount, request.resolution?.currency)}</>}</p>}
            {email && <div className="draft"><h3>Conditional email</h3>
              <p><strong>{string(email.args.subject)}</strong></p>
              <p className="message-copy">{edit?.customer_message ?? string(email.args.body)}</p></div>}
          </>}
        </>}
      </ConfirmationDialog>
    </div>
  </SectionCard>
}
