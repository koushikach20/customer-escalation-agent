import type {
  ApprovalDecision, ApprovalRequest, ApprovalStatus, AuditEvent, DemoRole,
  Fields, HealthResponse, ResolveRequest, ResolveResponse,
} from './contracts'

function isRecord(value: unknown): value is Fields {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number | null = null,
    readonly detail?: unknown,
    readonly retryAfter?: string | null,
    readonly requestId?: string,
  ) {
    super(message)
    this.name = 'ApiError'
  }
}

const statusMessages: Record<number, string> = {
  403: 'The selected reviewer role does not permit this decision.',
  404: 'The requested record was not found.',
  409: 'This request or decision conflicts with the stored record.',
  410: 'The approval has expired.',
  422: 'The API could not validate this submission.',
  503: 'The workflow is temporarily unavailable. Check the saved request before resubmitting.',
}

type Options = {
  signal?: AbortSignal
  body?: ResolveRequest | ApprovalDecision
  role?: DemoRole
  timeout?: number
  requestId?: string
}

function arrayResponse(body: unknown) { return Array.isArray(body) && body.every(isRecord) }
function resolutionResponse(body: unknown, requestId: string) {
  return isRecord(body) && body.request_id === requestId
    && ['pending_approval', 'completed', 'escalated', 'failed'].some(status => status === body.status)
}

export function createApiClient(base = import.meta.env.VITE_API_BASE_URL || '/api') {
  async function request<T>(path: string, validate: (body: unknown) => boolean, options: Options = {}): Promise<T> {
    const { body, role, timeout = 120_000, requestId, signal } = options
    const controller = new AbortController()
    const cancel = () => controller.abort()
    signal?.addEventListener('abort', cancel, { once: true })
    if (signal?.aborted) cancel()
    let timedOut = false
    const timer = setTimeout(() => { timedOut = true; cancel() }, timeout)
    try {
      const headers = new Headers({ Accept: 'application/json' })
      if (body) headers.set('Content-Type', 'application/json')
      if (role) headers.set('X-Role', role)
      const response = await fetch(`${base.replace(/\/+$/, '')}${path}`, {
        method: body ? 'POST' : 'GET',
        body: body ? JSON.stringify(body) : undefined,
        headers,
        signal: controller.signal,
      })
      const raw = await response.text()
      let data: unknown
      try { data = JSON.parse(raw) } catch { data = undefined }
      if (!response.ok) {
        const detail = isRecord(data) ? data.detail : undefined
        const message = typeof detail === 'string' ? detail : statusMessages[response.status]
        throw new ApiError(message ?? `API returned HTTP ${response.status}.`,
          response.status, detail, response.headers.get('Retry-After'), requestId)
      }
      if (!validate(data)) throw new ApiError('Unexpected API response.', response.status, undefined, null, requestId)
      return data as T
    } catch (error) {
      if (error instanceof ApiError || signal?.aborted) throw error
      const message = timedOut ? 'The API request timed out.' : 'The API could not be reached.'
      throw new ApiError(message, null, undefined, null, requestId)
    } finally {
      clearTimeout(timer)
      signal?.removeEventListener('abort', cancel)
    }
  }

  return {
    health: (signal?: AbortSignal) => request<HealthResponse>(
      '/health', value => isRecord(value) && value.status === 'ok',
      { signal, timeout: 5_000 },
    ),
    resolve: (body: ResolveRequest & { request_id: string }) => request<ResolveResponse>(
      '/resolve', value => resolutionResponse(value, body.request_id), { body, requestId: body.request_id },
    ),
    getRequest: (id: string, signal?: AbortSignal) => request<ResolveResponse>(
      `/requests/${encodeURIComponent(id)}`, value => resolutionResponse(value, id), { signal, requestId: id },
    ),
    trace: (id: string, signal?: AbortSignal) => request<AuditEvent[]>(
      `/requests/${encodeURIComponent(id)}/trace`, arrayResponse, { signal, requestId: id },
    ),
    approvals: (status: ApprovalStatus = 'pending', signal?: AbortSignal) => request<ApprovalRequest[]>(
      `/approvals?status=${status}`, arrayResponse, { signal },
    ),
    decide: (body: ApprovalDecision, role: DemoRole) => {
      const requestId = body.approval_id.replace(/^appr_/, '')
      return request<ResolveResponse>(`/approvals/${encodeURIComponent(body.approval_id)}/decision`,
        value => resolutionResponse(value, requestId), { body, role, requestId })
    },
  }
}

export const api = createApiClient()
