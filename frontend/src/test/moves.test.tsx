import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'
import { Moves } from '../pages/fund/Moves'

const move = { cusip: '000000AA1', ticker: 'AAA', name: 'Demo', kind: 'SPLIT' }

describe('mouvements', () => {
  it('présente les divisions comme probables et explique pourquoi', async () => {
    const body = {
      period: '2024-03-31',
      previous_period: '2023-12-31',
      gap: false,
      items: [{ ...move, shares_before: 1, shares_after: 2, value_before: 10, value_after: 10 }],
    }
    vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body))))
    render(<Moves cik="42" period="2024-03-31" />)

    expect((await screen.findAllByText(/Division probable/)).length).toBeGreaterThan(1)
    expect(screen.getByText(/nombre d'actions et le prix implicite/).textContent).toMatch(/se tromper/)
  })
})
