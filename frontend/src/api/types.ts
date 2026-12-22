/** Types du contrat API (spec 7). Poids, rendements et couverture sont des fractions. */

export interface Status {
  sec_contact_configured: boolean
  funds: number
  filings: number
}

export interface FundSummary {
  cik: string
  name: string
  filings: number
  latest_period: string | null
  latest_value: number | null
}

export interface FundRef {
  cik: string
  name: string
}

export type JobStatus = 'queued' | 'running' | 'done' | 'error'

export interface Job {
  id: number | string
  status: JobStatus
  ciks: string[]
  done: number
  total: number
  message: string
  log: string[]
  created_at: string
  finished_at: string | null
}

export interface PeriodSummary {
  period: string
  filing_date: string
  value: number
  positions: number
  hhi: number
  top10_weight: number
  options_value: number
  warnings: string[]
}

export interface Holding {
  cusip: string
  ticker: string | null
  name: string
  shares: number
  value: number
  weight: number
}

export interface HoldingsPage {
  period: string
  total: number
  items: Holding[]
}

export type MoveKind = 'NEW' | 'EXIT' | 'ADD' | 'REDUCE' | 'HOLD' | 'SPLIT'

export interface Move {
  cusip: string
  ticker: string | null
  name: string
  kind: MoveKind
  shares_before: number | null
  shares_after: number | null
  value_before: number | null
  value_after: number | null
}

export interface Moves {
  period: string
  previous_period: string | null
  gap: boolean
  items: Move[]
}

export interface ConsensusItem {
  cusip: string
  ticker: string | null
  name: string
  funds: number
  value: number
}

export interface Consensus {
  period: string | null
  items: ConsensusItem[]
}

export type Weighting = 'value' | 'equal'

export interface IndexRequest {
  ciks: string[]
  top_n: number
  weighting: Weighting
  start: string | null
}

export interface Stats {
  total_return: number | null
  annualized: number | null
  volatility: number | null
  max_drawdown: number | null
}

export interface SeriesPoint {
  date: string
  index: number
  benchmark: number | null
}

export interface Constituent {
  ticker: string
  name: string
  weight: number
}

export interface Rebalance {
  date: string
  coverage: number
  constituents: Constituent[]
}

export interface IndexResult {
  series: SeriesPoint[]
  stats: Stats
  benchmark_stats: Stats | null
  rebalances: Rebalance[]
  warnings: string[]
}
