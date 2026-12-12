import { queryOptions, useQueries, useQuery } from '@tanstack/react-query'
import { api } from './client'
import type { ApprovalStatus } from './contracts'

export function useHealth() {
  return useQuery({
    queryKey: ['health'],
    queryFn: ({ signal }) => api.health(signal),
    retry: false,
    refetchInterval: 30_000,
    staleTime: 15_000,
  })
}

// These reads can advance recovery or expire an approval on the server.
const workflowRead = { retry: false, refetchOnWindowFocus: false, refetchOnReconnect: false } as const

const waiting: (() => void)[] = []
let active = 0
const limit = 4

/** Limit shared workspace reads without holding a slot for an aborted fetch. */
async function bounded<T>(signal: AbortSignal, read: () => Promise<T>): Promise<T> {
  if (active < limit) active += 1
  else await new Promise<void>(resolve => waiting.push(resolve))
  try {
    signal.throwIfAborted()
    return await read()
  } finally {
    const next = waiting.shift()
    if (next) next()
    else active -= 1
  }
}

function requestOptions(id: string) {
  return queryOptions({
    ...workflowRead,
    queryKey: ['request', id],
    queryFn: ({ signal }) => bounded(signal, () => api.getRequest(id, signal)),
    enabled: Boolean(id),
  })
}

function traceOptions(id: string, ready: boolean) {
  return queryOptions({
    ...workflowRead,
    queryKey: ['trace', id],
    queryFn: ({ signal }) => bounded(signal, () => api.trace(id, signal)),
    enabled: Boolean(id) && ready,
  })
}

export function useRequest(id: string) {
  return useQuery(requestOptions(id))
}

export function useTrace(id: string, ready = true) {
  return useQuery(traceOptions(id, ready))
}

export function useWorkspaceRequests(ids: string[]) {
  return useQueries({ queries: ids.map(id => ({ ...requestOptions(id), staleTime: 30_000 })) })
}

export function useWorkspaceTraces(ids: string[]) {
  return useQueries({ queries: ids.map(id => ({ ...traceOptions(id, true), staleTime: 60_000 })) })
}

export function useApprovals(status: ApprovalStatus = 'pending') {
  return useQuery({
    ...workflowRead,
    queryKey: ['approvals', status],
    queryFn: ({ signal }) => api.approvals(status, signal),
    staleTime: 30_000,
  })
}
