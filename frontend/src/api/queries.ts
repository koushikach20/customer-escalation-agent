import { useQuery } from '@tanstack/react-query'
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

export function useRequest(id: string) {
  return useQuery({
    ...workflowRead,
    queryKey: ['request', id],
    queryFn: ({ signal }) => api.getRequest(id, signal),
    enabled: Boolean(id),
  })
}

export function useTrace(id: string, ready = true) {
  return useQuery({
    ...workflowRead,
    queryKey: ['trace', id],
    queryFn: ({ signal }) => api.trace(id, signal),
    enabled: Boolean(id) && ready,
  })
}

export function useApprovals(status: ApprovalStatus = 'pending') {
  return useQuery({
    ...workflowRead,
    queryKey: ['approvals', status],
    queryFn: ({ signal }) => api.approvals(status, signal),
  })
}
