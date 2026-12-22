import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router'
import { api } from '../api/client'
import type { FundSummary, PeriodSummary } from '../api/types'
import { Money } from '../components/Money'
import { Empty, ErrorState, HowToGetData, Loading } from '../components/States'
import { Warnings } from '../components/Warnings'
import { ExactAmounts } from '../lib/exactAmounts'
import { formatCompactDollars, formatDate, formatDecimal, formatInteger, formatPercent, formatQuarter } from '../lib/format'
import { useResource } from '../lib/useResource'
import { Consensus } from './fund/Consensus'
import { Evolution } from './fund/Evolution'
import { Holdings } from './fund/Holdings'
import { Moves } from './fund/Moves'

export default function FundsPage() {
  const { cik } = useParams()
  const navigate = useNavigate()
  const funds = useResource('funds', (signal) => api.funds(signal))
  const [exact, setExact] = useState(false)

  const list = funds.data
  const fallback = list?.find((fund) => fund.filings > 0)?.cik ?? list?.[0]?.cik

  useEffect(() => {
    if (!cik && fallback) navigate(`/fonds/${fallback}`, { replace: true })
  }, [cik, fallback, navigate])

  if (funds.error) return <ErrorState error={funds.error} onRetry={funds.reload} />
  if (!list) return <Loading />
  if (list.length === 0 || (!cik && !fallback)) {
    return (
      <Empty title="Aucun fonds en base.">
        <HowToGetData />
      </Empty>
    )
  }
  const fund = list.find((entry) => entry.cik === cik)

  return (
    <ExactAmounts value={exact}>
      <div className="with-rail">
        <FundRail funds={list} current={cik} />
        <div className="content">
          <label className="field fund-select">
            <span>Fonds</span>
            <select value={fund?.cik ?? ''} onChange={(event) => navigate(`/fonds/${event.target.value}`)}>
              {!fund && <option value="">Choisir un fonds</option>}
              {list.map((entry) => (
                <option key={entry.cik} value={entry.cik}>
                  {entry.name}
                  {entry.filings === 0 ? ' (aucune donnée)' : ''}
                </option>
              ))}
            </select>
          </label>
          {!cik ? (
            <Loading />
          ) : !fund ? (
            <Empty title={`Aucun fonds suivi avec le CIK ${cik}.`}>
              <p>Choisissez un autre fonds, ou ajoutez celui-ci depuis la page Collecte.</p>
            </Empty>
          ) : (
            <FundDetail key={fund.cik} fund={fund} exact={exact} onExact={setExact} />
          )}
        </div>
      </div>
    </ExactAmounts>
  )
}

function FundRail({ funds, current }: { funds: FundSummary[]; current: string | undefined }) {
  return (
    <nav className="rail" aria-label="Fonds suivis">
      <ul>
        {funds.map((fund) => (
          <li key={fund.cik}>
            <Link to={`/fonds/${fund.cik}`} aria-current={fund.cik === current ? 'page' : undefined}>
              <span className="rail-name">{fund.name}</span>
              <span className="rail-meta">
                {fund.latest_period
                  ? `${formatQuarter(fund.latest_period)} · ${formatCompactDollars(fund.latest_value)}`
                  : 'Aucune donnée'}
              </span>
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  )
}

function FundDetail({ fund, exact, onExact }: { fund: FundSummary; exact: boolean; onExact: (value: boolean) => void }) {
  const periods = useResource(fund.cik, (signal) => api.periods(fund.cik, signal))
  const [params, setParams] = useSearchParams()
  const requested = params.get('periode')

  const list = periods.data
  const selected = list?.find((p) => p.period === requested) ?? list?.[list.length - 1]

  // L'URL porte toujours le fonds et la période affichés.
  useEffect(() => {
    if (selected && selected.period !== requested) setParams({ periode: selected.period }, { replace: true })
  }, [selected, requested, setParams])

  return (
    <>
      <header className="page-head">
        <h1>{fund.name}</h1>
        <p className="subtitle">CIK {fund.cik} · rapports 13F-HR</p>
      </header>
      {periods.error ? (
        <ErrorState error={periods.error} onRetry={periods.reload} />
      ) : !list ? (
        <Loading />
      ) : !selected ? (
        <Empty title="Aucune donnée pour ce fonds.">
          <HowToGetData />
        </Empty>
      ) : (
        <>
          <div className="toolbar">
            <PeriodPicker periods={list} selected={selected.period} onSelect={(period) => setParams({ periode: period })} />
            <label className="check">
              <input type="checkbox" checked={exact} onChange={(event) => onExact(event.target.checked)} />
              Montants exacts
            </label>
          </div>
          <KeyFigures period={selected} />
          <Warnings title={`Avertissements sur les données, ${formatQuarter(selected.period)}`} warnings={selected.warnings} />
          <section aria-labelledby="evolution-title">
            <h2 id="evolution-title">Évolution</h2>
            <Evolution periods={list} selected={selected.period} />
          </section>
          <Holdings key={`h-${selected.period}`} cik={fund.cik} period={selected.period} />
          <Moves key={`m-${selected.period}`} cik={fund.cik} period={selected.period} />
          <Consensus key={`c-${selected.period}`} period={selected.period} />
        </>
      )}
    </>
  )
}

function PeriodPicker({ periods, selected, onSelect }: { periods: PeriodSummary[]; selected: string; onSelect: (period: string) => void }) {
  const index = periods.findIndex((p) => p.period === selected)
  const previous = periods[index - 1]
  const next = periods[index + 1]
  return (
    <div className="period-picker">
      <button type="button" aria-label="Trimestre précédent" disabled={!previous} onClick={() => previous && onSelect(previous.period)}>
        ←
      </button>
      <label>
        <span className="sr-only">Période</span>
        <select value={selected} onChange={(event) => onSelect(event.target.value)}>
          {[...periods].reverse().map((p) => (
            <option key={p.period} value={p.period}>
              {formatQuarter(p.period)} · {formatDate(p.period)}
              {p.warnings.length > 0 ? ' ▲' : ''}
            </option>
          ))}
        </select>
      </label>
      <button type="button" aria-label="Trimestre suivant" disabled={!next} onClick={() => next && onSelect(next.period)}>
        →
      </button>
    </div>
  )
}

function KeyFigures({ period }: { period: PeriodSummary }) {
  return (
    <dl className="figures">
      <div className="figure-main">
        <dt>Valeur en actions</dt>
        <dd>
          <Money value={period.value} />
        </dd>
      </div>
      <div>
        <dt>Lignes</dt>
        <dd>{formatInteger(period.positions)}</dd>
      </div>
      <div>
        <dt>Top 10</dt>
        <dd>{formatPercent(period.top10_weight)}</dd>
      </div>
      <div>
        <dt>
          <abbr title="Indice de Herfindahl-Hirschman : somme des carrés des poids, de 0 à 1">HHI</abbr>
        </dt>
        <dd>{formatDecimal(period.hhi, 3)}</dd>
      </div>
      <div>
        <dt>Options (à part)</dt>
        <dd>
          <Money value={period.options_value} />
        </dd>
      </div>
      <div>
        <dt>Déposé le</dt>
        <dd className="figure-date">{formatDate(period.filing_date)}</dd>
      </div>
    </dl>
  )
}
