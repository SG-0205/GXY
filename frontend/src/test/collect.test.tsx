import { act, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Job, Status } from '../api/types'
import CollectPage, { POLL_MS } from '../pages/CollectPage'

const job = (patch: Partial<Job> = {}): Job => ({
  id: 7,
  status: 'running',
  ciks: ['102909'],
  done: 0,
  total: 2,
  message: 'Démarrage',
  log: [],
  created_at: '2024-08-15T10:00:00Z',
  finished_at: null,
  ...patch,
})

interface Server {
  status: Status
  jobs: Job[]
  polls: Job[]
  create?: { status: number; body: unknown }
}

let server: Server
let calls: string[]

beforeEach(() => {
  vi.useFakeTimers()
  calls = []
  server = { status: { sec_contact_configured: true, funds: 1, filings: 0 }, jobs: [], polls: [] }
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const call = `${init?.method ?? 'GET'} ${url}`
      calls.push(call)
      const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
      if (call === 'GET /api/status') return json(server.status)
      if (call === 'GET /api/funds') {
        return json([{ cik: '102909', name: 'Vanguard Group', filings: 0, latest_period: null, latest_value: null }])
      }
      if (call === 'GET /api/jobs') return json(server.jobs)
      if (call === 'POST /api/jobs') return json(server.create?.body ?? job({ status: 'queued' }), server.create?.status ?? 202)
      if (call === 'GET /api/jobs/7') return json(server.polls.shift() ?? job())
      return json({ detail: 'inconnu' }, 404)
    }),
  )
  return () => {
    vi.useRealTimers()
  }
})

const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms))
const count = (call: string) => calls.filter((entry) => entry === call).length

async function open() {
  const view = render(
    <MemoryRouter>
      <CollectPage />
    </MemoryRouter>,
  )
  await advance(0)
  return view
}

const launch = () => screen.getByRole<HTMLButtonElement>('button', { name: /collecte/i })

async function start() {
  fireEvent.click(screen.getByRole('checkbox', { name: /Vanguard Group/ }))
  fireEvent.click(launch())
  await advance(0)
}

describe('écran de collecte', () => {
  it('explique le contact SEC manquant et désactive le lancement', async () => {
    server.status.sec_contact_configured = false
    await open()
    fireEvent.click(screen.getByRole('checkbox', { name: /Vanguard Group/ }))
    expect(screen.getByText(/GXY_SEC_CONTACT="/)).toBeTruthy()
    expect(launch().disabled).toBe(true)
  })

  it('ne sonde pas quand aucun job est actif', async () => {
    server.jobs = [job({ status: 'done' })]
    await open()
    await advance(POLL_MS * 3)
    expect(count('GET /api/jobs/7')).toBe(0)
  })

  it("sonde chaque seconde jusqu'à la fin, puis rafraîchit les fonds", async () => {
    server.polls = [
      job({ done: 1, log: ['A : erreur, XML illisible'] }),
      job({ status: 'done', done: 2, message: 'Terminé', log: ['A : erreur, XML illisible'] }),
    ]
    await open()
    await start()
    expect(count('POST /api/jobs')).toBe(1)
    expect(count('GET /api/jobs/7')).toBe(0)

    await advance(POLL_MS)
    expect(count('GET /api/jobs/7')).toBe(1)
    expect(screen.getByRole('log').textContent).toContain('XML illisible')
    expect(launch().disabled).toBe(true)

    const fundsBefore = count('GET /api/funds')
    await advance(POLL_MS)
    expect(count('GET /api/jobs/7')).toBe(2)
    expect(count('GET /api/funds')).toBe(fundsBefore + 1)

    await advance(POLL_MS * 5)
    expect(count('GET /api/jobs/7')).toBe(2)
  })

  it('reprend un job déjà actif au chargement et arrête au démontage', async () => {
    server.jobs = [job()]
    const view = await open()
    await advance(POLL_MS * 2)
    expect(count('GET /api/jobs/7')).toBe(2)
    view.unmount()
    await advance(POLL_MS * 5)
    expect(count('GET /api/jobs/7')).toBe(2)
  })

  it('montre le statut en erreur', async () => {
    server.jobs = [job()]
    server.polls = [job({ status: 'error', message: 'EDGAR a refusé la requête (403)' })]
    await open()
    await advance(POLL_MS)
    expect(screen.getByRole('alert').textContent).toContain('403')
    // Le message n'est affiché qu'une fois, sans répéter « La collecte a échoué ».
    expect(screen.getAllByText(/EDGAR a refusé la requête/)).toHaveLength(1)
  })

  it('sur un 409, affiche le détail et suit le job actif', async () => {
    await open()
    server.create = { status: 409, body: { detail: 'Une collecte est déjà en cours.' } }
    server.jobs = [job()]
    await start()
    expect(screen.getByText('Une collecte est déjà en cours.')).toBeTruthy()
    await advance(POLL_MS)
    expect(count('GET /api/jobs/7')).toBe(1)
  })
})
