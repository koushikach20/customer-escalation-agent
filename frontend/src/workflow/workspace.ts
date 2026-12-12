import { ApiError } from '../api/client'

export const validId = /^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$/

export const scenarios = [
  { id: 'S4', title: 'Duplicate charge', customer: 'C004', text: 'Customer was charged twice for order #3310.' },
  { id: 'S5', title: 'Legal threat', customer: 'C005', text: 'Customer is threatening legal action over a late delivery on order #2207.' },
]

export interface LocalRequest { id: string; at: string }
export type Submission = { request_id: string; customer_id: string | null; text: string }
const storageKey = `resolver.workspace:${import.meta.env.VITE_API_BASE_URL || '/api'}`

/** Return only valid local navigation records. Transaction state comes from the API. */
export function localRequests(): LocalRequest[] {
  try {
    const data: unknown = JSON.parse(localStorage.getItem(storageKey) ?? '[]')
    if (!Array.isArray(data)) return []
    return data.filter((item): item is LocalRequest =>
      item && typeof item.id === 'string' && validId.test(item.id)
      && typeof item.at === 'string' && Number.isFinite(Date.parse(item.at)),
    )
  } catch {
    return []
  }
}

/** Save only identifiers and timestamps, even for synthetic submissions. */
export function rememberRequest(id: string) {
  try {
    const records = localRequests()
    if (!records.some(record => record.id === id)) {
      localStorage.setItem(storageKey, JSON.stringify([{ id, at: new Date().toISOString() }, ...records].slice(0, 50)))
    }
  } catch {
    // Recovery remains available with the displayed ID if browser storage is blocked.
  }
}

export function errorText(error: unknown) {
  if (!(error instanceof Error)) return 'The API request failed.'
  if (!(error instanceof ApiError)) return error.message
  const issues = Array.isArray(error.detail) ? error.detail.flatMap(issue =>
    issue && typeof issue.msg === 'string'
      ? [`${Array.isArray(issue.loc) ? issue.loc.slice(1).join('.') : 'Input'} — ${issue.msg.replace(/^Value error, /, '')}`]
      : [],
  ) : []
  return [error.message, ...issues, error.status === 403 ? 'Check the selected demo role.' : '',
    error.retryAfter ? `Retry-After: ${error.retryAfter}.` : ''].filter(Boolean).join(' ')
}

export function uncertain(error: unknown) {
  return !(error instanceof ApiError) || error.status === null || error.status >= 500 || error.status < 400
}

export function money(amount: unknown, currency?: string) {
  if (typeof amount !== 'number' || !Number.isFinite(amount)) return 'Unavailable'
  if (!currency) return new Intl.NumberFormat().format(amount)
  try {
    return new Intl.NumberFormat(undefined, { style: 'currency', currency }).format(amount)
  } catch {
    return `${amount} ${currency}`
  }
}

export function Timestamp({ value }: { value?: string | null }) {
  const date = value ? new Date(value) : null
  if (!date || !Number.isFinite(date.getTime())) return 'Unavailable'
  const fraction = value?.match(/(\.\d+)(?:Z|[+-]\d{2}:\d{2})$/)?.[1]
  return date.toISOString().replace('T', ' ').replace(/\.\d{3}Z$/, `${fraction ?? ''} UTC`)
}

export function label(value: string) {
  return value.replaceAll('_', ' ')
}
