import { afterEach, describe, expect, it, vi } from 'vitest'
import { createApiClient } from './client'

afterEach(() => { vi.unstubAllGlobals(); vi.useRealTimers() })

function reply(data: unknown, options?: ResponseInit) {
  const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify(data), options))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

describe('FastAPI transport', () => {
  it('probes the configured health URL without a reviewer header', async () => {
    const fetch = reply({ status: 'ok' })
    await expect(createApiClient('/api/').health()).resolves.toEqual({ status: 'ok' })
    expect(fetch).toHaveBeenCalledWith('/api/health', expect.objectContaining({ method: 'GET' }))
    expect(fetch.mock.calls[0][1].headers.has('X-Role')).toBe(false)
  })

  it('rejects malformed successful responses', async () => {
    reply({ status: 'unknown' })
    await expect(createApiClient().health()).rejects.toMatchObject({ status: 200 })
  })

  it('keeps the submitted ID and server retry hint without replaying a mutation', async () => {
    const fetch = reply({ detail: 'Workflow busy' }, { status: 503, headers: { 'Retry-After': '1' } })
    await expect(createApiClient().resolve({ text: 'Synthetic request', request_id: 'req_test' }))
      .rejects.toMatchObject({ status: 503, retryAfter: '1', requestId: 'req_test' })
    expect(fetch).toHaveBeenCalledTimes(1)
    expect(JSON.parse(fetch.mock.calls[0][1].body).request_id).toBe('req_test')
  })

  it('sends the demo role only on the decision endpoint and preserves validation details', async () => {
    const detail = [{ loc: ['body', 'approver'], msg: 'Invalid reviewer', type: 'value_error' }]
    const fetch = reply({ detail }, { status: 422 })
    await expect(createApiClient().decide({ approval_id: 'appr_req_test', approver: 'reviewer', decision: 'reject' }, 'manager'))
      .rejects.toMatchObject({ status: 422, detail, requestId: 'req_test' })
    expect(fetch.mock.calls[0][0]).toBe('/api/approvals/appr_req_test/decision')
    expect(fetch.mock.calls[0][1].headers.get('X-Role')).toBe('manager')
  })
})
