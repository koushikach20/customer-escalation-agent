import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

function renderWorkspace(path = '/', online = true) {
  const fetch = vi.fn().mockResolvedValue(new Response(online ? '{"status":"ok"}' : '{}', {
    status: online ? 200 : 503,
  }))
  vi.stubGlobal('fetch', fetch)
  render(<QueryClientProvider client={new QueryClient()}>
    <MemoryRouter initialEntries={[path]} future={{ v7_startTransition: true, v7_relativeSplatPath: true }}>
      <App />
    </MemoryRouter>
  </QueryClientProvider>)
  return fetch
}

it('shows live health and labels unavailable metrics', async () => {
  renderWorkspace()
  await screen.findByText('API connected')
  screen.getByText('Synthetic demo')
  screen.getByText('Activity summary unavailable')
  fireEvent.click(screen.getByRole('link', { name: 'New request' }))
  screen.getByRole('heading', { name: 'New request' })
  expect(screen.getByRole('link', { name: 'New request' }).getAttribute('aria-current')).toBe('page')
})

it('keeps the approvals placeholder usable with FastAPI down and does not submit decisions', async () => {
  const fetch = renderWorkspace('/approvals', false)
  await screen.findByText('API unavailable')
  const role = screen.getByRole<HTMLSelectElement>('combobox', { name: 'Demo reviewer role' })
  fireEvent.change(role, { target: { value: 'manager' } })
  expect(role.value).toBe('manager')
  screen.getByText('Queue and decision controls are planned for P9.3.')
  expect(fetch).toHaveBeenCalledTimes(1)
})

it('preserves the identifier on the request detail route', () => {
  renderWorkspace('/requests/demo_1')
  screen.getByText('Request ID: demo_1')
})
