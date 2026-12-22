import { useEffect, useRef, useState, type FormEvent } from 'react'
import { api } from '../api/client'
import type { IndexRequest, IndexResult, Weighting } from '../api/types'
import { Empty, ErrorState, HowToGetData, Loading } from '../components/States'
import { useResource } from '../lib/useResource'
import { IndexReport } from './index/IndexReport'

export default function IndexPage() {
  const funds = useResource('funds', (signal) => api.funds(signal))
  const [ciks, setCiks] = useState<string[]>([])
  const [topN, setTopN] = useState('20')
  const [weighting, setWeighting] = useState<Weighting>('value')
  const [start, setStart] = useState('')
  const [pending, setPending] = useState(false)
  const [seconds, setSeconds] = useState(0)
  const [error, setError] = useState<Error>()
  const [outcome, setOutcome] = useState<{ request: IndexRequest; result: IndexResult }>()
  const controller = useRef<AbortController>(null)

  useEffect(() => () => controller.current?.abort(), [])

  useEffect(() => {
    if (!pending) return
    const timer = setInterval(() => setSeconds((value) => value + 1), 1000)
    return () => clearInterval(timer)
  }, [pending])

  const available = funds.data?.filter((fund) => fund.filings > 0) ?? []
  const top = Number(topN)
  const topValid = Number.isInteger(top) && top >= 1
  const canSubmit = ciks.length > 0 && topValid && !pending

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    // La référence bloque aussi un double envoi avant le nouveau rendu.
    if (!canSubmit || (controller.current && !controller.current.signal.aborted)) return
    const abort = new AbortController()
    controller.current = abort
    const request: IndexRequest = { ciks, top_n: top, weighting, start: start || null }
    setPending(true)
    setSeconds(0)
    setError(undefined)
    setOutcome(undefined)
    try {
      const result = await api.buildIndex(request, abort.signal)
      if (!abort.signal.aborted) setOutcome({ request, result })
    } catch (failure) {
      if (!abort.signal.aborted) setError(failure as Error)
    } finally {
      if (controller.current === abort) {
        controller.current = null
        setPending(false)
      }
    }
  }

  const cancel = () => {
    controller.current?.abort()
    controller.current = null
    setPending(false)
  }

  const names = new Map((funds.data ?? []).map((fund) => [fund.cik, fund.name]))

  return (
    <>
      <header className="page-head">
        <h1>Indices synthétiques</h1>
        <p className="subtitle">
          Répliquer les principales lignes d'un ou plusieurs fonds, rééquilibrées après chaque publication, face au SPY.
        </p>
      </header>
      {funds.error ? (
        <ErrorState error={funds.error} onRetry={funds.reload} />
      ) : !funds.data ? (
        <Loading />
      ) : available.length === 0 ? (
        <Empty title="Aucune donnée pour construire un indice.">
          <HowToGetData />
        </Empty>
      ) : (
        <form className="index-form" onSubmit={submit}>
          <fieldset className="index-funds">
            <legend>Fonds (poids moyens entre fonds)</legend>
            <ul className="choices choices-columns">
              {funds.data.map((fund) => (
                <li key={fund.cik}>
                  <label className="check">
                    <input
                      type="checkbox"
                      disabled={fund.filings === 0}
                      checked={ciks.includes(fund.cik)}
                      onChange={(event) =>
                        setCiks(event.target.checked ? [...ciks, fund.cik] : ciks.filter((c) => c !== fund.cik))
                      }
                    />
                    <span>{fund.name}</span>
                    {fund.filings === 0 && <span className="choice-meta">vide</span>}
                  </label>
                </li>
              ))}
            </ul>
          </fieldset>
          <label className="field">
            <span>Nombre de lignes (top N)</span>
            <input type="number" min={1} step={1} inputMode="numeric" value={topN} aria-invalid={!topValid} onChange={(event) => setTopN(event.target.value)} />
          </label>
          <fieldset>
            <legend>Pondération</legend>
            {(
              [
                ['value', 'Par valeur détenue'],
                ['equal', 'Équipondérée'],
              ] as const
            ).map(([value, label]) => (
              <label className="check" key={value}>
                <input type="radio" name="weighting" value={value} checked={weighting === value} onChange={() => setWeighting(value)} />
                {label}
              </label>
            ))}
          </fieldset>
          <label className="field">
            <span>Début (facultatif)</span>
            <input type="date" value={start} onChange={(event) => setStart(event.target.value)} />
          </label>
          <div className="index-submit">
            <button type="submit" className="primary" disabled={!canSubmit}>
              {pending ? 'Calcul en cours…' : "Construire l'indice"}
            </button>
            {ciks.length === 0 && <span className="hint">Cochez au moins un fonds.</span>}
          </div>
        </form>
      )}

      {pending && (
        <div className="pending">
          <Loading label="Calcul de l'indice… La première exécution télécharge les cours et peut durer une minute." />
          <p className="hint">
            <span aria-hidden="true">{seconds} s écoulées</span>
          </p>
          <button type="button" onClick={cancel}>
            Annuler
          </button>
        </div>
      )}
      {error && <ErrorState error={error} />}
      {outcome && <IndexReport {...outcome} names={names} />}

      <p className="disclaimer">
        Simulation à des fins de démonstration. Les performances passées ne préjugent pas des performances futures ;
        rien ici ne constitue un conseil en investissement.
      </p>
    </>
  )
}
