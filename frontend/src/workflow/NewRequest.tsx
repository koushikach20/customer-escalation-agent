import { useQueryClient } from '@tanstack/react-query'
import { useRef, useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ApiError, api } from '../api/client'
import { Button, ErrorState, Field, LoadingState, PageHeader, SectionCard } from '../components/ui'
import { errorText, rememberRequest, requestLink, scenarios, uncertain, validId, type Submission } from './workspace'

export function NewRequestPage() {
  const [params] = useSearchParams()
  const preset = scenarios.find(item => item.id === params.get('scenario'))
  const [customer, setCustomer] = useState(preset?.customer ?? '')
  const [complaint, setComplaint] = useState(preset?.text ?? '')
  const [attempt, setAttempt] = useState<Submission>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [recovery, setRecovery] = useState<'check' | 'missing' | null>(null)
  const lock = useRef(false)
  const navigate = useNavigate()
  const cache = useQueryClient()

  async function submit(event: FormEvent) {
    event.preventDefault()
    if (lock.current || recovery === 'check') return
    const text = complaint.trim()
    if (!text || Array.from(complaint).length > 2000) {
      setError('Enter a complaint containing 1 to 2,000 characters.')
      return
    }
    const body = attempt ?? { request_id: crypto.randomUUID(), customer_id: customer.trim() || null, text }
    lock.current = true
    setAttempt(body)
    setBusy(true)
    setError('')
    rememberRequest(body.request_id)
    try {
      const data = await api.resolve(body)
      cache.setQueryData(['request', body.request_id], data)
      cache.setQueryData(['submission', body.request_id], body)
      void cache.invalidateQueries({ queryKey: ['approvals'] })
      navigate(`/requests/${body.request_id}`)
    } catch (failure) {
      setError(errorText(failure))
      if (uncertain(failure) || (failure instanceof ApiError && failure.status === 409)) setRecovery('check')
      else {
        setAttempt(undefined)
        setRecovery(null)
      }
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  async function recover() {
    if (!attempt || lock.current) return
    lock.current = true
    setBusy(true)
    setError('')
    try {
      const data = await api.getRequest(attempt.request_id)
      cache.setQueryData(['request', attempt.request_id], data)
      navigate(`/requests/${attempt.request_id}`)
    } catch (failure) {
      setError(errorText(failure))
      if (failure instanceof ApiError && failure.status === 404) setRecovery('missing')
    } finally {
      lock.current = false
      setBusy(false)
    }
  }

  return <>
    <PageHeader title="New request" description="Submit a synthetic refund or escalation request." />
    <SectionCard title="Request submission">
      <form className="workflow-form" onSubmit={submit}>
        <div className="workflow-actions">
          {scenarios.map(item => <Button key={item.id} disabled={busy || Boolean(attempt)} onClick={() => {
            setCustomer(item.customer)
            setComplaint(item.text)
          }}>{item.id} {item.title}</Button>)}
        </div>
        <Field id="customer" label="Customer ID (optional)" value={customer} disabled={busy || Boolean(attempt)}
          onChange={event => setCustomer(event.target.value)} />
        <label className="field">Customer complaint
          <textarea rows={6} required value={complaint} disabled={busy || Boolean(attempt)}
            onChange={event => setComplaint(event.target.value)} />
        </label>
        {attempt && <p className="technical">Request ID {attempt.request_id}</p>}
        {error && <ErrorState message={error} />}
        {busy && <LoadingState message="Waiting for the workflow to finish. It may gather evidence and verify a resolution." />}
        {recovery && <p>{recovery === 'missing'
          ? 'The request was not found. You can explicitly resubmit the same input and request ID.'
          : 'The outcome may be uncertain. Look up the original request before attempting another submission.'}</p>}
        <div className="workflow-actions">
          {recovery !== 'check' && <Button className="primary" type="submit" disabled={busy}>
            {recovery === 'missing' ? 'Resubmit same request' : 'Submit request'}
          </Button>}
          {recovery && <Button disabled={busy} onClick={() => void recover()}>Check saved request</Button>}
        </div>
      </form>
    </SectionCard>
    <RequestLookup />
  </>
}

export function RequestLookup() {
  const [id, setId] = useState('')
  const navigate = useNavigate()
  return <SectionCard title="Find an existing request">
    <form className="workflow-form" onSubmit={event => {
      event.preventDefault()
      if (validId.test(id.trim())) navigate(requestLink(id.trim()))
    }}>
      <Field id="request-lookup" label="Request ID" value={id} onChange={event => setId(event.target.value)} />
      <div><Button type="submit" disabled={!validId.test(id.trim())}>Open request</Button></div>
    </form>
  </SectionCard>
}

export function ScenariosPage() {
  return <>
    <PageHeader title="Demo scenarios" description="Choose a synthetic input. Golden expectations describe the test cases. Actual results appear after submission." />
    <div className="workflow-grid">{scenarios.map(item => <SectionCard key={item.id} title={`${item.id} ${item.title}`}>
      <div className="workflow-form">
        <p className="muted">{item.capability}{item.customer && <> · Customer {item.customer}</>}</p>
        <p className="draft">{item.text}</p>
        <div><h3>Golden expectation</h3><p>{item.expected}</p></div>
        {'limitation' in item && <p className="notice">{item.limitation}</p>}
        <div><Link className="button" to={`/requests/new?scenario=${item.id}`}>Use {item.id} input</Link></div>
      </div>
    </SectionCard>)}</div>
  </>
}
