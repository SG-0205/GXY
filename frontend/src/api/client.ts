/** Unique point d'accès à l'API : toutes les requêtes et erreurs passent ici. */
import type {
  Consensus,
  FundRef,
  FundSummary,
  HoldingsPage,
  IndexRequest,
  IndexResult,
  Job,
  Moves,
  PeriodSummary,
  Status,
} from './types'

export type ApiErrorKind = 'unreachable' | 'http' | 'invalid'

export const UNREACHABLE_MESSAGE =
  'Le serveur GXY ne répond pas : lancez `uv run gxy serve`, puis réessayez.'

export class ApiError extends Error {
  readonly kind: ApiErrorKind
  readonly status: number | null

  constructor(kind: ApiErrorKind, message: string, status: number | null = null) {
    super(message)
    this.name = 'ApiError'
    this.kind = kind
    this.status = status
  }
}

/** `detail` est une chaîne, ou la liste d'erreurs de validation de FastAPI. */
function readDetail(body: unknown): string | null {
  if (typeof body !== 'object' || body === null || !('detail' in body)) return null
  const { detail } = body
  if (typeof detail === 'string') return detail
  if (!Array.isArray(detail)) return null
  const messages = detail.flatMap((entry: unknown) =>
    typeof entry === 'object' && entry !== null && 'msg' in entry ? [String(entry.msg)] : [],
  )
  return messages.length > 0 ? messages.join(' ; ') : null
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  let response: Response
  let text: string
  try {
    response = await fetch(`/api${path}`, init)
    text = await response.text()
  } catch (error) {
    if (init.signal?.aborted) throw error
    throw new ApiError('unreachable', UNREACHABLE_MESSAGE)
  }

  let body: unknown
  let isJson = true
  try {
    body = JSON.parse(text)
  } catch {
    isJson = false
  }

  const { status } = response
  if (isJson && response.ok) return body as T
  if (isJson) {
    throw new ApiError('http', readDetail(body) ?? `Erreur du serveur (HTTP ${status}).`, status)
  }
  // Backend arrêté derrière le proxy de développement : 5xx sans corps.
  if ([502, 503, 504].includes(status) || (status === 500 && text.trim() === '')) {
    throw new ApiError('unreachable', UNREACHABLE_MESSAGE, status)
  }
  throw new ApiError('invalid', `Réponse inattendue du serveur (HTTP ${status}, non JSON).`, status)
}

function post<T>(path: string, body: unknown, signal?: AbortSignal): Promise<T> {
  return request<T>(path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
    signal,
  })
}

function query(params: Record<string, string | number | null | undefined>): string {
  const search = new URLSearchParams()
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined) search.set(key, String(value))
  }
  const text = search.toString()
  return text ? `?${text}` : ''
}

const fund = (cik: string) => `/funds/${encodeURIComponent(cik)}`

export const api = {
  status: (signal?: AbortSignal) => request<Status>('/status', { signal }),
  funds: (signal?: AbortSignal) => request<FundSummary[]>('/funds', { signal }),
  searchFunds: (q: string, signal?: AbortSignal) =>
    request<FundRef[]>(`/funds/search${query({ q })}`, { signal }),
  addFund: (cik: string) => post<FundRef>('/funds', { cik }),
  createJob: (ciks: string[], limit: number | null) => post<Job>('/jobs', { ciks, limit }),
  jobs: (signal?: AbortSignal) => request<Job[]>('/jobs', { signal }),
  job: (id: Job['id'], signal?: AbortSignal) =>
    request<Job>(`/jobs/${encodeURIComponent(String(id))}`, { signal }),
  periods: (cik: string, signal?: AbortSignal) =>
    request<PeriodSummary[]>(`${fund(cik)}/periods`, { signal }),
  holdings: (cik: string, period: string, limit: number, offset: number, signal?: AbortSignal) =>
    request<HoldingsPage>(`${fund(cik)}/holdings${query({ period, limit, offset })}`, { signal }),
  moves: (cik: string, period: string, signal?: AbortSignal) =>
    request<Moves>(`${fund(cik)}/moves${query({ period })}`, { signal }),
  consensus: (period: string | null, signal?: AbortSignal) =>
    request<Consensus>(`/consensus${query({ period })}`, { signal }),
  buildIndex: (body: IndexRequest, signal?: AbortSignal) =>
    post<IndexResult>('/index', body, signal),
}
