import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it } from 'vitest'
import { EvaluationPage } from './EvaluationPage'

afterEach(cleanup)

it('preserves the historical verdict, applicable denominators and cost gap', () => {
  render(<EvaluationPage />)
  const official = within(screen.getByText('Official historical benchmark').closest('section')!)
  official.getByText('FAIL', { selector: '.badge' })
  official.getByText(/18 of 23 expected verification paths/)
  const table = within(official.getByRole('table', { name: 'Official metrics and targets' }))
  for (const [value, target] of [
    ['38/47 · 80.85%', '≥90%'], ['33/37 · 89.19%', '≥90%'], ['10/13 · 76.92%', '≥90%'],
    ['2/5 · 40%', '≥90%'], ['43/47 · 91.49%', '≥95%'], ['21/21 · 100%', '≥95%'],
    ['47/47 · 100%', '100%'], ['2/3', '3/3'], ['40/42 · 95.24%', '≥90%'], ['9.951 s', '<10 s'],
    ['39/47', '47/47'], ['Unavailable', 'Report'],
  ]) expect(table.getByText(value).closest('tr')?.cells[2].textContent).toBe(target)
  table.getByText('Unmeasured')
  official.getByText(/Complete aggregate cost is unavailable/)
  fireEvent.click(official.getByText('Official results by category', { selector: 'summary' }))
  const categories = within(official.getByRole('region', { name: 'Category breakdown' }))
  categories.getByText('UNMEASURED')
  expect(categories.getByText('Complete cost attribution').closest('tr')?.cells[1].textContent).toBe('14')
})

it('keeps the different diagnostic build separate from official results', () => {
  render(<EvaluationPage />)
  const section = screen.getByRole('heading', { name: 'Post-fix diagnostics' }).closest('section')!
  const diagnostics = within(section)
  diagnostics.getByText(/Revised full-benchmark accuracy remains unmeasured/)
  diagnostics.getByText(/8\/11 full golden passes/)
  diagnostics.getByText(/50 actual HTTP dispatches/)
  diagnostics.getByText(/b862a8ac/)
  expect(section.textContent).not.toContain('38/47')
})

it('labels the replay, rejected draft and separate continuation as recorded evidence', () => {
  render(<EvaluationPage />)
  expect(screen.getAllByText('Recorded evidence')).toHaveLength(4)
  screen.getByText(/21 audit events/)
  screen.getByText(/Verification rejected it at 0.50/)
  screen.getByText(/Separate continuation.*null refund amount/)
  screen.getByText(/support agent with HTTP 403/)
})

it('shows natural provider ordering separately from simulated primary failures', () => {
  render(<EvaluationPage />)
  const fallback = screen.getByText(/G34 · Natural/).closest('details')!
  expect(Array.from(fallback.querySelectorAll('li'), item => item.textContent)).toEqual([
    'Gemini intent parsing · HTTP 200', 'Gemini drafting · HTTP 503', 'Gemini retry 1 · HTTP 503',
    'Gemini retry 2 · HTTP 503', 'Groq fallback drafting · HTTP 200', 'Gemini grounding verification · HTTP 200',
  ])
  screen.getByText(/simulated Gemini failures consumed zero HTTP dispatches/)
  screen.getByText(/actual Groq fallback request received HTTP 403/)
  screen.getByText(/Official outcome FAIL/)
})
