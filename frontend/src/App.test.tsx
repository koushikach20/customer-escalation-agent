import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function renderWorkspace(path = '/', online = true) {
  localStorage.clear()
  const fetch = vi.fn((url: string) => Promise.resolve(new Response(!online ? '{}' : url.includes('/approvals') ? '[]' : '{"status":"ok"}', {
    status: online ? 200 : 503,
  })))
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <App />
    </MemoryRouter>
  </QueryClientProvider>)
  return fetch
}

it('shows live health and an empty workspace', async () => {
  renderWorkspace()
  await screen.findByText('API connected')
  screen.getByText('Synthetic demo')
  screen.getByText('No workspace requests yet')
  fireEvent.click(screen.getByRole('link', { name: 'New request' }))
  screen.getByRole('heading', { name: 'New request' })
  expect(screen.getByRole('link', { name: 'New request' }).getAttribute('aria-current')).toBe('page')
})

it('reports an unavailable approval queue without submitting a decision', async () => {
  const fetch = renderWorkspace('/approvals', false)
  await screen.findByText('API unavailable')
  await screen.findByRole('alert')
  screen.getByRole('combobox', { name: 'Approval status' })
  expect(fetch).toHaveBeenCalledTimes(2)
})

it('preserves the identifier on the request detail route', async () => {
  renderWorkspace('/requests/demo_1', false)
  screen.getByText('Request ID: demo_1')
  await screen.findByRole('alert')
})

it('opens historical evaluation from navigation without evaluation API requests', () => {
  const fetch = renderWorkspace('/evaluation')
  expect(screen.getByRole('link', { name: 'Evaluation' }).getAttribute('aria-current')).toBe('page')
  screen.getByRole('heading', { name: 'Evaluation & Reliability' })
  expect(fetch.mock.calls.every(([url]) => url.endsWith('/health'))).toBe(true)
})
